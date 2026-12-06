"""Backend FastAPI cho ứng dụng FoodScan (Desktop App + Mobile PWA)."""
import ipaddress
import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Optional

import segno
from fastapi import FastAPI, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

ROOT = Path(__file__).resolve().parent
WORKSPACE_ROOT = ROOT.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from keyword_module import check_query_is_food, extract_keywords
from ocr_module import SuryaOCR
from search_module import search_product

STATIC_DIR = ROOT / "static"
ICONS_DIR = STATIC_DIR / "icons"
IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".bmp"}
MAX_UPLOAD_BYTES = 20 * 1024 * 1024
DEFAULT_PORT = int(os.getenv("FOODSCAN_PORT", "8080"))

_ocr_instance: Optional[SuryaOCR] = None
_ocr_loading = True
_ocr_error: Optional[str] = None
_ocr_lock = threading.Lock()

# Quản lý tiến trình Cloudflare Tunnel tùy chọn để cài PWA qua 4G / HTTPS
_tunnel_lock = threading.Lock()
_tunnel_proc: Optional[subprocess.Popen] = None
_tunnel_url: Optional[str] = None
_tunnel_starting = False
_tunnel_error: Optional[str] = None
_tunnel_log_path: Optional[Path] = None
_active_port = DEFAULT_PORT


def set_active_port(port: int):
    global _active_port
    _active_port = int(port)


def get_lan_ips() -> list[str]:
    """Lấy danh sách IPv4 mạng LAN thực của Laptop (ưu tiên IP chính đang ra mạng)."""
    found: list[str] = []
    primary = ""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            primary = s.getsockname()[0]
            if primary:
                found.append(primary)
    except OSError:
        pass

    try:
        for ip in socket.gethostbyname_ex(socket.gethostname())[2]:
            if ip not in found:
                found.append(ip)
    except OSError:
        pass

    valid: list[str] = []
    for ip in found:
        try:
            addr = ipaddress.IPv4Address(ip)
            if addr.is_loopback or addr.is_link_local or addr.is_unspecified:
                continue
            valid.append(ip)
        except ValueError:
            continue

    def sort_key(ip: str):
        if ip == primary:
            return (0, ip)
        if ip.startswith("192.168."):
            return (1, ip)
        if ip.startswith("10."):
            return (2, ip)
        if ip.startswith("172."):
            return (3, ip)
        return (4, ip)

    valid.sort(key=sort_key)
    return valid


def stop_tunnel():
    """Dừng sạch tiến trình Cloudflare Tunnel ngầm khi tắt phần mềm."""
    global _tunnel_proc, _tunnel_url, _tunnel_starting, _tunnel_log_path
    with _tunnel_lock:
        if _tunnel_proc is not None:
            try:
                if _tunnel_proc.poll() is None:
                    _tunnel_proc.terminate()
                    try:
                        _tunnel_proc.wait(timeout=3)
                    except subprocess.TimeoutExpired:
                        _tunnel_proc.kill()
            except Exception:
                pass
            _tunnel_proc = None
        _tunnel_url = None
        _tunnel_starting = False
        if _tunnel_log_path and _tunnel_log_path.exists():
            try:
                _tunnel_log_path.unlink()
            except OSError:
                pass
            _tunnel_log_path = None


def _start_tunnel_worker(port: int):
    global _tunnel_proc, _tunnel_url, _tunnel_starting, _tunnel_error, _tunnel_log_path
    try:
        tools_dir = WORKSPACE_ROOT / ".tools"
        tools_dir.mkdir(parents=True, exist_ok=True)
        cf_exe = tools_dir / "cloudflared.exe"

        if not cf_exe.exists() or cf_exe.stat().st_size < 1_000_000:
            url = "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-windows-amd64.exe"
            tmp_exe = tools_dir / "cloudflared.tmp.exe"
            urllib.request.urlretrieve(url, str(tmp_exe))
            tmp_exe.replace(cf_exe)

        log_path = Path(tempfile.gettempdir()) / f"foodscan_cf_{port}.log"
        if log_path.exists():
            try:
                log_path.unlink()
            except OSError:
                pass

        flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        proc = subprocess.Popen(
            [
                str(cf_exe),
                "tunnel",
                "--url",
                f"http://127.0.0.1:{port}",
                "--no-autoupdate",
                "--logfile",
                str(log_path),
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=flags,
        )
        with _tunnel_lock:
            _tunnel_proc = proc
            _tunnel_log_path = log_path

        found_url = None
        for _ in range(35):
            if proc.poll() is not None:
                break
            if log_path.exists():
                content = log_path.read_text(encoding="utf-8", errors="ignore")
                m = re.search(r"https://[a-z0-9-]+\.trycloudflare\.com", content)
                if m:
                    found_url = m.group(0)
                    break
            time.sleep(1)

        with _tunnel_lock:
            if found_url:
                _tunnel_url = found_url
                _tunnel_error = None
            else:
                _tunnel_error = "Không tạo được đường dẫn HTTPS lúc này. Hãy thử lại hoặc dùng chung Wi-Fi."
    except Exception as e:
        with _tunnel_lock:
            _tunnel_error = f"Không bật được đường dẫn HTTPS: {e}"
    finally:
        with _tunnel_lock:
            _tunnel_starting = False


def _load_ocr_bg():
    global _ocr_instance, _ocr_loading, _ocr_error
    try:
        _ocr_instance = SuryaOCR()
        print(f">> [READY] FoodScan đã sẵn sàng trên cổng {_active_port}")
    except Exception as e:
        _ocr_error = str(e)
        print(f">> [ERROR] Không nạp được bộ đọc ảnh: {e}")
    finally:
        _ocr_loading = False


@asynccontextmanager
async def lifespan(app: FastAPI):
    t = threading.Thread(target=_load_ocr_bg, daemon=True)
    t.start()
    try:
        yield
    finally:
        stop_tunnel()


app = FastAPI(title="FoodScan — Tra Cứu Thực Phẩm", lifespan=lifespan)

if ICONS_DIR.exists():
    app.mount("/icons", StaticFiles(directory=str(ICONS_DIR)), name="icons")


# ---------- Trang chính & Tài nguyên chuẩn PWA ----------

@app.get("/", response_class=HTMLResponse)
def index():
    html_file = STATIC_DIR / "index.html"
    if not html_file.exists():
        raise HTTPException(status_code=404, detail="Không tìm thấy static/index.html")
    return FileResponse(str(html_file))


@app.get("/manifest.json")
def manifest():
    mf = STATIC_DIR / "manifest.json"
    if not mf.exists():
        raise HTTPException(status_code=404, detail="Không tìm thấy manifest.json")
    return FileResponse(str(mf), media_type="application/manifest+json")


@app.get("/sw.js")
def service_worker():
    sw = STATIC_DIR / "sw.js"
    if not sw.exists():
        raise HTTPException(status_code=404, detail="Không tìm thấy sw.js")
    return FileResponse(
        str(sw),
        media_type="application/javascript",
        headers={"Service-Worker-Allowed": "/", "Cache-Control": "no-cache"},
    )


@app.get("/favicon.ico")
def favicon():
    ico = ICONS_DIR / "app_icon.ico"
    if not ico.exists():
        raise HTTPException(status_code=404, detail="Không tìm thấy favicon")
    return FileResponse(str(ico), media_type="image/x-icon")


# ---------- API Trạng thái & Cài đặt App lên Điện thoại (Cách B) ----------

def _detect_cloud_url(request: Request) -> str:
    """Nhận diện URL HTTPS công khai khi chạy trên Cloud (Azure, HF Spaces, Render...)."""
    for env_key in (
        "SPACE_HOST",
        "CONTAINER_APP_HOSTNAME",
        "WEBSITE_HOSTNAME",
        "RENDER_EXTERNAL_HOSTNAME",
    ):
        host = (os.getenv(env_key) or "").strip().rstrip("/")
        if host:
            if host.startswith(("http://", "https://")):
                return host
            return f"https://{host}"

    if (request.headers.get("x-forwarded-proto") or "").split(",")[0].strip().lower() == "https":
        host_hdr = (
            request.headers.get("x-forwarded-host") or request.headers.get("host") or ""
        ).split(",")[0].strip().rstrip("/")
        if (
            host_hdr
            and not host_hdr.startswith(("localhost", "127.0.0.1"))
            and not host_hdr.lower().endswith(".trycloudflare.com")
        ):
            return f"https://{host_hdr}"
    return ""


@app.get("/api/health")
def health(request: Request):
    is_cloud = bool(_detect_cloud_url(request) or (os.getenv("CONTAINER_APP_NAME") or "").strip())
    return {
        "ocr_ready": _ocr_instance is not None,
        "ocr_loading": _ocr_loading,
        "ocr_error": _ocr_error,
        "api_key_configured": bool((os.getenv("GEMINI_API_KEY") or "").strip()),
        "app_name": "FoodScan",
        "is_cloud": is_cloud,
    }


@app.get("/api/install-info")
def install_info(
    request: Request,
    port: Optional[int] = Query(default=None),
    prefer: Optional[str] = Query(default=None),
):
    cloud_url = _detect_cloud_url(request)

    if cloud_url:
        qr_svg = segno.make(cloud_url).svg_data_uri(scale=6, border=2, dark="#1e1b4b")
        return {
            "install_url": cloud_url,
            "qr_svg": qr_svg,
            "lan_urls": [],
            "tunnel_url": cloud_url,
            "tunnel_starting": False,
            "tunnel_error": None,
            "is_cloud": True,
        }

    use_port = port or _active_port
    lan_ips = get_lan_ips()
    lan_urls = [f"http://{ip}:{use_port}" for ip in lan_ips]

    with _tunnel_lock:
        t_url = _tunnel_url if (_tunnel_proc is None or _tunnel_proc.poll() is None) else None
        t_starting = _tunnel_starting
        t_error = _tunnel_error

    chosen = ""
    if prefer and (prefer in lan_urls or prefer == t_url):
        chosen = prefer
    elif t_url:
        chosen = t_url
    elif lan_urls:
        chosen = lan_urls[0]
    else:
        chosen = f"http://localhost:{use_port}"

    qr_svg = segno.make(chosen).svg_data_uri(scale=6, border=2, dark="#1e1b4b")
    return {
        "install_url": chosen,
        "qr_svg": qr_svg,
        "lan_urls": lan_urls,
        "tunnel_url": t_url,
        "tunnel_starting": t_starting,
        "tunnel_error": t_error,
        "is_cloud": False,
    }


@app.post("/api/install-info/start-tunnel")
def start_tunnel_api(port: Optional[int] = Query(default=None)):
    global _tunnel_starting, _tunnel_error
    use_port = port or _active_port
    with _tunnel_lock:
        if _tunnel_url and _tunnel_proc and _tunnel_proc.poll() is None:
            return {"status": "ready", "tunnel_url": _tunnel_url}
        if _tunnel_starting:
            return {"status": "starting", "tunnel_url": None}
        _tunnel_starting = True
        _tunnel_error = None

    threading.Thread(target=_start_tunnel_worker, args=(use_port,), daemon=True).start()
    return {"status": "starting", "tunnel_url": None}


# ---------- Luồng Quét & Tra cứu 3 bước ----------

def _sse(event: str, payload: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"


@app.post("/api/scan")
async def scan_image(file: UploadFile = File(...)):
    if _ocr_error:
        raise HTTPException(status_code=500, detail="Hệ thống đọc ảnh đang gặp sự cố, vui lòng mở lại FoodScan.")
    if _ocr_instance is None:
        raise HTTPException(
            status_code=503,
            detail="FoodScan đang khởi động, vui lòng đợi vài giây rồi thử lại.",
        )

    suffix = Path(file.filename or "upload.jpg").suffix.lower()
    if suffix not in IMAGE_EXTS:
        suffix = ".jpg"
    data = await file.read()
    if not data:
        raise HTTPException(status_code=400, detail="File ảnh trống, vui lòng chọn ảnh khác.")
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="Ảnh quá lớn (tối đa 20MB). Vui lòng chọn ảnh nhẹ hơn.")

    fd, raw_tmp = tempfile.mkstemp(suffix=suffix, prefix="foodscan_")
    os.close(fd)
    temp_path = Path(raw_tmp)
    temp_path.write_bytes(data)
    display_name = file.filename or "anh_bao_bi.jpg"

    def event_stream():
        t_start = time.time()
        try:
            yield _sse("status", {"step": 1, "message": "Đang đọc chữ trên bao bì..."})
            with _ocr_lock:
                ocr_res = _ocr_instance.extract(temp_path)
            ocr_res["image"] = display_name
            yield _sse("ocr", ocr_res)

            yield _sse("status", {"step": 2, "message": "Đang nhận diện tên & kiểm tra sản phẩm..."})
            kw_res = extract_keywords(ocr_res["raw_text"])
            yield _sse("keywords", kw_res)

            if not kw_res.get("is_food", True):
                yield _sse("non_food", kw_res)
                total = round(time.time() - t_start, 2)
                yield _sse("done", {"total_time": total, "image": display_name, "is_food": False})
                return

            yield _sse("status", {"step": 3, "message": "Đang tổng hợp thông tin & nơi bán..."})
            search_res = search_product(kw_res, ocr_res["raw_text"])
            search_res["is_food"] = True
            yield _sse("search", search_res)

            total = round(time.time() - t_start, 2)
            yield _sse("done", {"total_time": total, "image": display_name, "is_food": True})
        except ValueError as ve:
            yield _sse("error", {"message": str(ve)})
        except Exception as e:
            yield _sse("error", {"message": f"Không thể xử lý ảnh lúc này: {e}"})
        finally:
            if temp_path.exists():
                try:
                    temp_path.unlink()
                except OSError:
                    pass

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


class SearchOnlyRequest(BaseModel):
    query: str
    keywords: dict = {}
    raw_text: str = ""
    keep_ocr_context: bool = False


@app.post("/api/search-only")
def search_only(req: SearchOnlyRequest):
    q = (req.query or "").strip()
    if not q:
        raise HTTPException(status_code=400, detail="Vui lòng nhập tên sản phẩm cần tìm.")
    t0 = time.time()
    chk = check_query_is_food(q)
    if not chk.get("is_food", True):
        return {
            "is_food": False,
            "detected_category": chk.get("detected_category") or "Ngoài lĩnh vực thực phẩm",
            "non_food_warning": chk.get("non_food_warning")
            or f'Từ khóa "{q}" không thuộc nhóm thực phẩm hoặc đồ uống.',
            "results": [],
            "info_results": [],
            "shop_results": [],
            "summary": "",
            "search_time": round(time.time() - t0, 2),
        }
    req_kw = req.keywords or {}
    effective_kw = {
        "is_food": True,
        "detected_category": chk.get("detected_category") or "Thực phẩm / Đồ uống",
        "brand": chk.get("brand") or (req_kw.get("brand", "") if req.keep_ocr_context else ""),
        "product_name": chk.get("product_name") or q,
        "variant": chk.get("variant") or (req_kw.get("variant", "") if req.keep_ocr_context else ""),
        "main_ingredients": list(req_kw.get("main_ingredients") or []) if req.keep_ocr_context else [],
        "search_query": chk.get("search_query") or q,
    }
    use_raw_text = (req.raw_text or "") if req.keep_ocr_context else ""
    res = search_product(effective_kw, use_raw_text)
    res["is_food"] = True
    res["keywords"] = effective_kw
    return res


if __name__ == "__main__":
    import uvicorn

    set_active_port(DEFAULT_PORT)
    uvicorn.run(app, host="0.0.0.0", port=DEFAULT_PORT)
