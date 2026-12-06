"""Tầng 3: Tìm kiếm thông tin sản phẩm trên Web và tóm tắt."""
import re
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

from ddgs import DDGS

from keyword_module import call_gemini

# Thử lần lượt nhiều backend vì có backend ddgs hay trả về rỗng
SEARCH_ATTEMPTS = [
    {"region": "vn-vi", "backend": "bing"},
    {"region": "vn-vi"},
    {"region": "wt-wt", "backend": "bing"},
    {"region": "wt-wt"},
]

MARKETPLACE_DOMAINS = (
    "shopee.vn",
    "lazada.vn",
    "tiki.vn",
    "sendo.vn",
    "tiktok.com",
    "websosanh.vn",
    "beecost.vn",
    "iprice.vn",
    "chotot.com",
    "amazon.com",
    "ebay.com",
    "facebook.com",
)

SUPERMARKET_DOMAINS = (
    "bachhoaxanh.com",
    "lottemart.vn",
    "emartmall.com.vn",
    "winmart.vn",
    "cooponline.vn",
    "aeoneshop.com",
    "mmvietnam.com",
    "annam-gourmet.com",
    "namanmarket.com",
    "kamereo.vn",
    "concung.com",
    "bibomart.com.vn",
    "kidsplaza.vn",
    "hasaki.vn",
    "guardian.com.vn",
    "tiemchay.com",
    "trungsoncare.com",
    "kingfoodmart.com",
    "farmersmarket.vn",
    "organica.vn",
    "homefarm.vn",
    "satrafoods.com.vn",
    "go-vietnam.vn",
    "topsmarket.vn",
    "fujimart.vn",
)

HYBRID_DOMAINS = (
    "nhathuoclongchau.com.vn",
    "pharmacity.vn",
    "nhathuocankhang.com",
    "avakids.com",
)

HYBRID_INFO_PATHS = (
    "/bai-viet/",
    "/me-va-be/",
    "/tin-tuc/",
    "/goc-suc-khoe/",
    "/blog",
)

OFFICIAL_BRAND_DOMAINS = (
    "vinamilk.com.vn",
    "thmilk.vn",
    "nutifood.com",
    "dutchlady.com.vn",
    "nestle.com.vn",
    "milo.com.vn",
    "ajinomoto.com.vn",
    "acecookvietnam.vn",
    "masanconsumer.com",
    "suntorypepsico.vn",
    "pepsico.com",
    "coca-cola.com",
    "hersheyland.com",
    "cheerios.com",
    "generalmills.com",
    "danonfoods.com",
    "capheongbau.com",
    "hoff.vn",
    "chinsu.com",
    "omachi.com.vn",
    "kokomi.vn",
    "vifon.com.vn",
    "bibica.com.vn",
    "orion.vn",
    "richy.com.vn",
    "laviewater.com",
    "tanhiphat.com.vn",
    "trungnguyenlegend.com",
    "highlandscoffee.com.vn",
    "phuclong.com.vn",
    "vinacafe-bh.com",
    "cholimexfood.com.vn",
    "vissan.com.vn",
    "cpfoods.vn",
    "dalatmilk.vn",
    "mocchaumilk.com",
    "lothamilk.vn",
    "yakult.vn",
    "ensure.com.vn",
    "quakeroats.com",
    "oishi.com.vn",
)

NUTRITION_INFO_DOMAINS = (
    "wikipedia.org",
    "vinmec.com",
    "hellobacsi.com",
    "suckhoedoisong.vn",
    "medlatec.vn",
    "tamanhhospital.vn",
    "vda.org.vn",
    "vfa.gov.vn",
    "moh.gov.vn",
    "vnexpress.net",
    "tuoitre.vn",
    "thanhnien.vn",
    "dantri.com.vn",
)

SHOP_PATH_MARKERS = ("/product/", "/products/", "/san-pham/", "/collections/")
SHOP_TEXT_MARKERS = ("giá tốt", "đặt online", "mua ngay", "giỏ hàng", "thùng ", "gói lẻ")


def _norm_slug(s: str) -> str:
    """Chuẩn hóa chuỗi bỏ dấu tiếng Việt và ký tự đặc biệt để so khớp domain."""
    if not s:
        return ""
    s = s.replace("đ", "d").replace("Đ", "D")
    nfd = unicodedata.normalize("NFD", s)
    ascii_only = "".join(ch for ch in nfd if unicodedata.category(ch) != "Mn")
    return re.sub(r"[^a-z0-9]", "", ascii_only.lower())


def _host_matches(host: str, domains: tuple[str, ...]) -> bool:
    return any(host == d or host.endswith("." + d) for d in domains)


def _canonical_url(url: str) -> str:
    try:
        parsed = urlparse((url or "").strip())
        host = parsed.netloc.lower()
        if host.startswith("www."):
            host = host[4:]
        path = parsed.path.lower().rstrip("/")
        filtered_q = [
            (k, v)
            for k, v in parse_qsl(parsed.query, keep_blank_values=False)
            if not k.lower().startswith("utm_")
        ]
        query = urlencode(sorted(filtered_q))
        return urlunparse(("", host, path, "", query, ""))
    except Exception:
        return (url or "").strip().lower().rstrip("/")


def classify_result(item: dict, brand: str = "") -> tuple[int, str, str]:
    """Phân loại kết quả tìm kiếm trả về (tier, category, source_type)."""
    url = item.get("url") or ""
    parsed = urlparse(url)
    host = parsed.netloc.lower()
    if host.startswith("www."):
        host = host[4:]
    path = parsed.path.lower()

    if _host_matches(host, MARKETPLACE_DOMAINS):
        return (4, "shop", "Sàn TMĐT")

    if _host_matches(host, SUPERMARKET_DOMAINS):
        return (3, "shop", "Siêu thị / Cửa hàng")

    if _host_matches(host, HYBRID_DOMAINS):
        if any(seg in path for seg in HYBRID_INFO_PATHS):
            return (1, "info", "Dinh dưỡng & Sức khỏe")
        return (3, "shop", "Siêu thị / Cửa hàng")

    brand_slug = _norm_slug(brand)
    host_slug = re.sub(r"[^a-z0-9]", "", host.split(":")[0])
    if _host_matches(host, OFFICIAL_BRAND_DOMAINS) or (
        len(brand_slug) >= 3 and brand_slug in host_slug
    ):
        return (0, "info", "Trang chính hãng")

    if _host_matches(host, NUTRITION_INFO_DOMAINS):
        return (1, "info", "Dinh dưỡng & Sức khỏe")

    text_blob = f"{item.get('title', '')} {item.get('snippet', '')}".lower()
    if any(seg in path for seg in SHOP_PATH_MARKERS) or any(
        kw in text_blob for kw in SHOP_TEXT_MARKERS
    ):
        return (3, "shop", "Cửa hàng trực tuyến")

    return (2, "info", "Thông tin sản phẩm")


def clean_title(title: str) -> str:
    """Làm sạch lỗi tiêu đề dính nhiều thẻ sản phẩm của Bing/ddgs."""
    t = re.sub(r"\s+", " ", (title or "")).strip()
    if not t:
        return "Trang sản phẩm"
    # Cắt tại các vị trí dính chuỗi đặc trưng của carousel Bing
    end_patterns = [
        r"\.\.\.(?=[A-ZÀ-Ỹ])",
        r"[A-ZÀ-Ỹ]{3}(?=[A-ZÀ-Ỹ][a-zà-ỹ])",
        r"\d(?:ml|Ml|ML|mg|Mg|kg|Kg|g|G|l|L)(?=[A-ZÀ-Ỹ])",
        r"[a-zà-ỹ]{3}(?=[A-ZÀ-Ỹ][a-zà-ỹ]+\s)",
        r"\)(?=[A-ZÀ-Ỹ][a-zà-ỹ]+)",
    ]
    for pat in end_patterns:
        m = re.search(pat, t)
        if m and m.end() >= 15:
            t = t[: m.end()].strip()
    t = t.rstrip(" .|-–—")
    if len(t) > 110:
        t = t[:107].rsplit(" ", 1)[0].rstrip(" .|-–—") + "..."
    return t


def _search_once(query, max_results):
    clean_q = query.replace("®", "").replace("™", "").replace("©", "").strip()
    if not clean_q:
        return []
    for kwargs in SEARCH_ATTEMPTS:
        try:
            raw = DDGS().text(clean_q, max_results=max_results, **kwargs)
            if raw:
                return [
                    {
                        "title": clean_title(r.get("title") or ""),
                        "url": r.get("href") or "",
                        "snippet": re.sub(r"\s+", " ", (r.get("body") or "")).strip(),
                    }
                    for r in raw
                    if r.get("href")
                ]
        except Exception:
            continue
    return []


def web_search(query, max_results=8, fallback_query="", brand=""):
    """Tìm kiếm 2 nhánh song song (thông tin + sản phẩm), khử trùng và xếp thông tin trước mua bán."""
    q = (query or "").strip()
    fb = (fallback_query or "").strip()

    raw_items = []
    if q:
        info_items = []
        direct = []
        with ThreadPoolExecutor(max_workers=2) as executor:
            f_info = executor.submit(
                _search_once, f"{q} thông tin thành phần dinh dưỡng", max_results=6
            )
            f_direct = executor.submit(_search_once, q, max_results=6)
            try:
                info_items = f_info.result() or []
            except Exception:
                info_items = []
            try:
                direct = f_direct.result() or []
            except Exception:
                direct = []
        if not direct and fb and fb != q:
            try:
                direct = _search_once(fb, max_results=6) or []
            except Exception:
                direct = []
        raw_items.extend(info_items)
        raw_items.extend(direct)
    elif fb:
        try:
            raw_items.extend(_search_once(fb, max_results=6) or [])
        except Exception:
            pass

    seen = set()
    scored = []
    for idx, item in enumerate(raw_items):
        key = _canonical_url(item.get("url", ""))
        if not key or key in seen:
            continue
        seen.add(key)
        tier, category, source_type = classify_result(item, brand=brand)
        enriched = dict(item)
        enriched["category"] = category
        enriched["source_type"] = source_type
        scored.append((tier, idx, enriched))

    scored.sort(key=lambda x: (x[0], x[1]))

    info_cap = min(4, max_results)
    shop_cap = min(4, max(0, max_results - 0))
    info_results = [x[2] for x in scored if x[2]["category"] == "info"][:info_cap]
    shop_results = [x[2] for x in scored if x[2]["category"] == "shop"][:shop_cap]
    return (info_results + shop_results)[:max_results]


SUMMARY_PROMPT = """Bạn là trợ lý tra cứu thông tin thực phẩm.
Thông tin đọc từ bao bì:
- Thương hiệu: {brand}
- Sản phẩm: {product_name}
- Đặc điểm: {variant}
- Thành phần chính: {ingredients}

Văn bản OCR thô:
\"\"\"
{raw_text}
\"\"\"

Kết quả tìm kiếm Web:
{web}

Hãy viết bản tóm tắt tiếng Việt tối đa 150 từ gồm 3 phần ngắn:
**Mô tả sản phẩm:** ...
**Thành phần / dinh dưỡng nổi bật:** ...
**Lưu ý (dị ứng, bảo quản):** ...
Chỉ dùng thông tin có trên bao bì hoặc trong kết quả tìm kiếm, không bịa thêm."""


def summarize(keywords, raw_text, results):
    web = "\n".join(
        f"{i}. {r['title']} - {r['snippet']} ({r['url']})" for i, r in enumerate(results, 1)
    ) or "(Không có kết quả tìm kiếm)"
    prompt = SUMMARY_PROMPT.format(
        brand=keywords.get("brand") or "(không rõ)",
        product_name=keywords.get("product_name") or "(không rõ)",
        variant=keywords.get("variant") or "(không rõ)",
        ingredients=", ".join(keywords.get("main_ingredients") or []) or "(không rõ)",
        raw_text=raw_text,
        web=web,
    )
    try:
        return call_gemini(prompt, json_mode=False).strip() or "(Không tạo được tóm tắt)"
    except Exception:
        return "(Không tạo được tóm tắt)"


def search_product(keywords, raw_text):
    start = time.time()
    fallback_q = " ".join(x for x in (keywords.get("brand"), keywords.get("product_name")) if x)
    all_results = web_search(
        keywords.get("search_query", ""),
        max_results=8,
        fallback_query=fallback_q,
        brand=keywords.get("brand", ""),
    )
    info_results = [r for r in all_results if r.get("category") == "info"]
    shop_results = [r for r in all_results if r.get("category") == "shop"]
    summary = summarize(keywords, raw_text, all_results)
    return {
        "results": all_results,
        "info_results": info_results,
        "shop_results": shop_results,
        "summary": summary,
        "search_time": round(time.time() - start, 2),
    }
