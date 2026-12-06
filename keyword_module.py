"""Tầng 2: Kiểm tra đúng lĩnh vực thực phẩm & rút trích từ khóa bằng Gemini."""
import json
import os
import re
import time
from pathlib import Path

from dotenv import load_dotenv
from google import genai
from google.genai import errors, types

load_dotenv(Path(__file__).parent / ".env")

MODEL_CANDIDATES = ["gemini-3.5-flash-lite", "gemini-3.1-flash-lite", "gemini-flash-lite-latest"]
_client = None
LAST_MODEL = {"name": ""}


def _get_client():
    global _client
    if _client is not None:
        return _client
    api_key = (os.getenv("GEMINI_API_KEY") or "").strip()
    if not api_key:
        raise RuntimeError(
            "Thiếu GEMINI_API_KEY. Hãy dán khóa vào file .env (trên máy) "
            "hoặc thêm vào mục Secrets / Environment variables trên Cloud (Azure, Hugging Face...)."
        )
    _client = genai.Client(api_key=api_key)
    return _client


def _to_bool(val, default=True) -> bool:
    if isinstance(val, bool):
        return val
    if isinstance(val, str):
        low = val.strip().lower()
        if low in ("false", "0", "no", "sai", "khong", "không"):
            return False
        if low in ("true", "1", "yes", "dung", "đúng"):
            return True
    if isinstance(val, (int, float)):
        return bool(val)
    return default


PROMPT = """Bạn là bộ kiểm duyệt lĩnh vực & trích xuất từ khóa cho ứng dụng tra cứu bao bì THỰC PHẨM (FoodScan).
Dưới đây là văn bản OCR (có thể sai chính tả, rớt dấu) đọc từ một hình ảnh người dùng vừa tải lên:

\"\"\"
{raw_text}
\"\"\"

Quy tắc phân loại lĩnh vực (is_food):
- is_food = true: Thực phẩm, đồ uống, nước giải khát, sữa, trà/cà phê, bánh kẹo, ngũ cốc, mì/phở ăn liền, đồ hộp, gia vị nấu ăn (hạt nêm, nước mắm, dầu ăn, tương...), nguyên liệu nấu ăn, nông sản đóng gói, thực phẩm bảo vệ sức khỏe / vitamin dạng uống/ăn.
- is_food = false: Mỹ phẩm, dầu gội, sữa tắm, kem đánh răng, nước rửa chén/bột giặt/hóa phẩm gia dụng, thiết bị điện tử, quần áo, sách vở / tài liệu học tập / đề thi, hóa đơn dịch vụ điện nước, biển báo, ảnh người/phong cảnh/vật dụng không ăn uống được, thuốc đặc trị kê đơn không phải thực phẩm bổ sung.

Nhiệm vụ:
1. Xác định is_food (true hoặc false).
2. Nếu is_food = false: điền detected_category (VD: "Mỹ phẩm / Chăm sóc cá nhân", "Tài liệu / Sách vở", "Hóa phẩm gia dụng", "Thiết bị điện tử"...) và viết non_food_warning (1-2 câu cảnh báo lịch sự bằng tiếng Việt giải thích nội dung ảnh là gì và nhắc người dùng chụp/tải ảnh bao bì thực phẩm hoặc đồ uống). Để search_query rỗng "".
3. Nếu is_food = true:
   - Sửa lỗi chính tả / rớt dấu nhẹ do OCR theo ngữ cảnh tiếng Việt.
   - Bỏ thông tin rác: HSD, NSX, hướng dẫn bảo quản, địa chỉ công ty, mã vạch, mã phụ gia (471, 407...), số % dinh dưỡng lẻ.
   - Nếu bao bì không có thương hiệu, suy luận loại thực phẩm từ thành phần. Tuyệt đối không để search_query rỗng.

Chỉ trả về JSON hợp lệ, không giải thích, với đúng các khóa:
{{
  "is_food": true,
  "detected_category": "Thực phẩm / Đồ uống",
  "non_food_warning": "",
  "brand": "thương hiệu, chuỗi rỗng nếu không có",
  "product_name": "tên sản phẩm hoặc loại thực phẩm",
  "variant": "hương vị / khối lượng / đặc điểm nổi bật",
  "main_ingredients": ["thành phần chính 1", "thành phần chính 2"],
  "search_query": "chuỗi từ khóa tìm kiếm tối ưu bằng tiếng Việt, tối đa 12 từ"
}}"""

QUERY_CHECK_PROMPT = """Bạn là bộ lọc lĩnh vực & chuẩn hóa từ khóa cho ứng dụng tra cứu THỰC PHẨM (FoodScan).
Kiểm tra xem từ khóa tìm kiếm sau có thuộc nhóm thực phẩm, đồ uống, gia vị, nguyên liệu nấu ăn hoặc thực phẩm bổ sung ăn/uống được hay không:

Từ khóa: "{query}"

Quy tắc:
- Nếu is_food = false: điền detected_category phù hợp, viết non_food_warning (1-2 câu cảnh báo lịch sự bằng tiếng Việt giải thích từ khóa này không phải thực phẩm và mời nhập tên thực phẩm/đồ uống), và để chuỗi rỗng "" cho brand, product_name, variant, search_query.
- Nếu is_food = true: để non_food_warning là "", đồng thời chuẩn hóa thông tin sản phẩm sang tiếng Việt có dấu, viết hoa đẹp (VD: "sua tuoi vinamilk it duong" -> brand: "Vinamilk", product_name: "Sữa tươi tiệt trùng Vinamilk ít đường", variant: "ít đường", search_query: "sữa tươi tiệt trùng Vinamilk ít đường").

Chỉ trả về JSON hợp lệ, không giải thích, với đúng các khóa:
{{
  "is_food": true,
  "detected_category": "Thực phẩm / Đồ uống (hoặc nhóm khác nếu không phải thực phẩm)",
  "non_food_warning": "",
  "brand": "thương hiệu, chuỗi rỗng nếu không rõ",
  "product_name": "tên sản phẩm chuẩn hóa tiếng Việt có dấu, viết hoa đẹp",
  "variant": "hương vị / khối lượng / dung tích nếu có trong từ khóa, chuỗi rỗng nếu không rõ",
  "search_query": "chuỗi từ khóa tìm kiếm tối ưu bằng tiếng Việt, tối đa 12 từ"
}}"""


def call_gemini(prompt, json_mode=False):
    """Gọi Gemini, tự thử lại khi 429 và tự chuyển model khi 404."""
    client = _get_client()
    config = types.GenerateContentConfig(
        temperature=0.2,
        response_mime_type="application/json" if json_mode else None,
    )
    last_err = None
    for model in MODEL_CANDIDATES:
        for attempt in range(3):
            try:
                resp = client.models.generate_content(model=model, contents=prompt, config=config)
                LAST_MODEL["name"] = model
                return resp.text or ""
            except errors.ClientError as e:
                last_err = e
                code = getattr(e, "code", None)
                if code == 429:
                    time.sleep(5 * (attempt + 1))
                    continue
                if code == 404:
                    break
                raise
    raise RuntimeError(f"Gemini không phản hồi được: {last_err}")


def _parse_json(text):
    text = (text or "").strip()
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.IGNORECASE).strip()
    return json.loads(text)


def _fallback(raw_text):
    lines = [l.strip() for l in (raw_text or "").splitlines() if l.strip()]
    return {
        "is_food": True,
        "detected_category": "Thực phẩm / Đồ uống",
        "non_food_warning": "",
        "brand": "",
        "product_name": "",
        "variant": "",
        "main_ingredients": [],
        "search_query": " ".join(lines[:2]),
    }


def extract_keywords(raw_text):
    start = time.time()
    cleaned = (raw_text or "").strip()
    if not cleaned:
        return {
            "is_food": False,
            "detected_category": "Không phát hiện chữ trên ảnh",
            "non_food_warning": (
                "Không đọc được nội dung chữ trên ảnh (có thể là ảnh đồ vật không nhãn mác, "
                "phong cảnh hoặc ảnh quá mờ). Vui lòng chụp rõ phần chữ trên bao bì thực phẩm!"
            ),
            "brand": "",
            "product_name": "",
            "variant": "",
            "main_ingredients": [],
            "search_query": "",
            "kw_time": round(time.time() - start, 2),
            "model": "(kiểm tra nhanh)",
        }

    try:
        data = _parse_json(call_gemini(PROMPT.format(raw_text=cleaned), json_mode=True))
        is_food = _to_bool(data.get("is_food", True), default=True)
        detected_category = str(data.get("detected_category", "") or "").strip()
        warning = str(data.get("non_food_warning", "") or "").strip()

        if not is_food:
            result = {
                "is_food": False,
                "detected_category": detected_category or "Ngoài lĩnh vực thực phẩm",
                "non_food_warning": warning
                or "Nội dung trong hình ảnh không thuộc nhóm thực phẩm hoặc đồ uống. Vui lòng chụp hoặc tải ảnh bao bì thực phẩm!",
                "brand": str(data.get("brand", "") or "").strip(),
                "product_name": str(data.get("product_name", "") or "").strip(),
                "variant": "",
                "main_ingredients": [],
                "search_query": "",
            }
        else:
            result = {
                "is_food": True,
                "detected_category": detected_category or "Thực phẩm / Đồ uống",
                "non_food_warning": "",
                "brand": str(data.get("brand", "") or "").strip(),
                "product_name": str(data.get("product_name", "") or "").strip(),
                "variant": str(data.get("variant", "") or "").strip(),
                "main_ingredients": [
                    str(x).strip()
                    for x in (data.get("main_ingredients") or [])
                    if str(x).strip()
                ],
                "search_query": str(data.get("search_query", "") or "").strip(),
            }
            if not result["search_query"]:
                result["search_query"] = (
                    " ".join(x for x in (result["brand"], result["product_name"], result["variant"]) if x)
                    or _fallback(cleaned)["search_query"]
                )
    except Exception as e:
        print(f"  [!] Lỗi Gemini ở tầng Keyword, dùng phương án dự phòng: {e}")
        result = _fallback(cleaned)

    result["kw_time"] = round(time.time() - start, 2)
    result["model"] = LAST_MODEL["name"] or "(dự phòng)"
    return result


def check_query_is_food(query: str) -> dict:
    """Kiểm tra lĩnh vực thực phẩm & chuẩn hóa thông tin từ khóa người dùng gõ tay."""
    q = (query or "").strip()
    if not q:
        return {
            "is_food": False,
            "detected_category": "Từ khóa trống",
            "non_food_warning": "Vui lòng nhập tên sản phẩm thực phẩm hoặc đồ uống cần tra cứu.",
            "brand": "",
            "product_name": "",
            "variant": "",
            "search_query": "",
        }
    try:
        data = _parse_json(call_gemini(QUERY_CHECK_PROMPT.format(query=q.replace('"', '\\"')), json_mode=True))
        is_food = _to_bool(data.get("is_food", True), default=True)
        cat = str(data.get("detected_category", "") or "").strip()
        warn = str(data.get("non_food_warning", "") or "").strip()
        if not is_food:
            if not warn:
                warn = f'Từ khóa "{q}" không thuộc lĩnh vực thực phẩm hoặc đồ uống. Vui lòng nhập tên thực phẩm cần tra cứu!'
            return {
                "is_food": False,
                "detected_category": cat or "Ngoài lĩnh vực thực phẩm",
                "non_food_warning": warn,
                "brand": "",
                "product_name": "",
                "variant": "",
                "search_query": "",
            }
        brand = str(data.get("brand", "") or "").strip()
        product_name = str(data.get("product_name", "") or "").strip() or q
        variant = str(data.get("variant", "") or "").strip()
        search_query = str(data.get("search_query", "") or "").strip() or q
        return {
            "is_food": True,
            "detected_category": cat or "Thực phẩm / Đồ uống",
            "non_food_warning": "",
            "brand": brand,
            "product_name": product_name,
            "variant": variant,
            "search_query": search_query,
        }
    except Exception as e:
        print(f"  [!] Không kiểm tra được lĩnh vực từ khóa, tạm cho qua: {e}")
        return {
            "is_food": True,
            "detected_category": "Thực phẩm / Đồ uống",
            "non_food_warning": "",
            "brand": "",
            "product_name": q,
            "variant": "",
            "search_query": q,
        }
