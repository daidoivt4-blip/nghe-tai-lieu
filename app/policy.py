"""Cổng tra cứu & Tự động cập nhật Văn bản mới của ĐẢNG, QUỐC HỘI và CHÍNH PHỦ
từ Cổng Xây dựng chính sách, pháp luật - Chính phủ (xaydungchinhsach.chinhphu.vn) và Báo Chính phủ.
"""
from __future__ import annotations

import gzip
import html as html_lib
import re
import threading
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor

from bs4 import BeautifulSoup

from .catalog import fold_vi

XDCS = "https://xaydungchinhsach.chinhphu.vn"
BCP = "https://baochinhphu.vn"

_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "vi,en;q=0.8",
    "Accept-Encoding": "gzip",
    "Cache-Control": "no-cache",
}

_CACHE: dict[str, tuple[float, list[dict]]] = {}
_CACHE_TTL = 600.0  # 10 phút

# Khóa điều tiết cho endpoint /timeline/search.htm (tránh cache 1 giây theo đường dẫn trên CDN)
_TIMELINE_LOCK = threading.Lock()
_LAST_TIMELINE_TS = 0.0

_URL_DATE_RE = re.compile(r"-1\d{2}(\d{2})(0[1-9]|1[0-2])(0[1-9]|[12]\d|3[01])\d{5,}\.htm$")
_DOC_NUM_RE = re.compile(r"\b(\d{1,4}(?:/\d{4})?[-/][A-ZĐ]{1,7}\d{0,2}(?:[-/][A-ZĐ0-9]{1,9})?)\b")

ISSUER_LABELS = {
    "party": "Văn bản của Đảng",
    "na": "Quốc hội · Luật",
    "gov": "Chính phủ · Thủ tướng",
}
ISSUER_SERIES = {
    "party": "Văn bản mới của Đảng",
    "na": "Luật & Nghị quyết Quốc hội mới",
    "gov": "Nghị định & Chính sách Chính phủ mới",
}


def _fetch_text(url: str, timeout: int = 10) -> str:
    req = urllib.request.Request(url, headers=_HEADERS)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = r.read(480_000)
    if raw[:2] == b"\x1f\x8b":
        raw = gzip.decompress(raw)
    return raw.decode("utf-8", errors="ignore")


def _date_from_url(url: str) -> str:
    m = _URL_DATE_RE.search(url)
    if m:
        return f"{m.group(3)}/{m.group(2)}/20{m.group(1)}"
    return ""


def _date_sort_key(date_str: str) -> tuple[int, int, int]:
    if not date_str or "/" not in date_str:
        return (0, 0, 0)
    parts = date_str.split("/")
    if len(parts) == 3:
        try:
            return (int(parts[2]), int(parts[1]), int(parts[0]))
        except ValueError:
            pass
    return (0, 0, 0)


def _clean(s: str) -> str:
    s = html_lib.unescape(re.sub(r"<[^>]+>", " ", s or ""))
    return re.sub(r"\s+", " ", s).strip()


def classify_issuer(title: str, desc: str = "") -> str:
    """Phân loại cơ quan ban hành: 'party' (Đảng) | 'na' (Quốc hội) | 'gov' (Chính phủ)."""
    combined = f"{title} {desc}"
    up = combined.upper()
    ft = fold_vi(combined)

    # 1) Dấu hiệu Văn bản của Đảng (BCH Trung ương, Bộ Chính trị, Ban Bí thư, số hiệu /TW)
    if re.search(r"[-/](?:NQ|CT|KL|QĐ|QD|TB|KH|HD)/TW\b", up) or any(
        kw in ft
        for kw in (
            "bo chinh tri",
            "ban bi thu",
            "ban chap hanh trung uong",
            "trung uong dang",
            "tong bi thu",
            "dai hoi dang",
            "dang vien",
            "to chuc dang",
            "che do dang phi",
        )
    ):
        return "party"

    # 2) Dấu hiệu Quốc hội / UBTVQH / Luật / Pháp lệnh
    if (
        re.search(r"/(?:QH|UBTVQH)\d{1,2}\b", up)
        or re.search(r"\b(?:toan van:?\s*)?(?:luat|bo luat|phap lenh|hien phap)\b", ft)
        or any(
            kw in ft
            for kw in (
                "quoc hoi thong qua",
                "nghi quyet cua quoc hoi",
                "nghi quyet quoc hoi",
                "uy ban thuong vu quoc hoi",
                "ubtvqh",
                "chu tich quoc hoi",
                "lenh cua chu tich nuoc ve",
            )
        )
    ):
        # Tránh nhầm "Nghị định hướng dẫn thi hành Luật..." (thuộc Chính phủ)
        if not re.search(r"\b(?:nghi dinh|thong tu)\b", fold_vi(title[:45])):
            return "na"

    return "gov"


def extract_code(title: str) -> str:
    m = _DOC_NUM_RE.search((title or "").upper())
    return m.group(1) if m else ""


def _badge_for(title: str, issuer: str) -> str:
    low = title.lower()
    prefix = {"party": "ĐẢNG", "na": "QUỐC HỘI", "gov": "CHÍNH PHỦ"}.get(issuer, "")
    if "toàn văn" in low:
        return f"TOÀN VĂN · {prefix}" if prefix else "TOÀN VĂN"
    if "nghị quyết" in low:
        return f"NGHỊ QUYẾT · {prefix}" if prefix else "NGHỊ QUYẾT"
    if "chỉ thị" in low:
        return f"CHỈ THỊ · {prefix}" if prefix else "CHỈ THỊ"
    if "kết luận" in low:
        return f"KẾT LUẬN · {prefix}" if prefix else "KẾT LUẬN"
    if "quy định" in low:
        return f"QUY ĐỊNH · {prefix}" if prefix else "QUY ĐỊNH"
    if "luật" in low:
        return "LUẬT · QUỐC HỘI"
    if "nghị định" in low:
        return "NGHỊ ĐỊNH · CP"
    if "thông tư" in low:
        return "THÔNG TƯ"
    if "điểm mới" in low or "chính sách mới" in low:
        return "CHÍNH SÁCH MỚI"
    return prefix or "VĂN BẢN"


def _make_item(title: str, url: str, desc: str, source: str) -> dict:
    issuer = classify_issuer(title, desc)
    return {
        "title": title,
        "url": url,
        "desc": desc[:220],
        "date": _date_from_url(url),
        "source": source,
        "issuer": issuer,
        "code": extract_code(title),
        "badge": _badge_for(title, issuer),
        "full": "toàn văn" in title.lower(),
    }


def _parse_rss(url: str, source: str) -> list[dict]:
    out: list[dict] = []
    try:
        xml_txt = _fetch_text(url)
        root = ET.fromstring(xml_txt)
        for it in root.findall(".//item"):
            title = _clean(it.findtext("title") or "")
            link = (it.findtext("link") or "").strip()
            desc = _clean(it.findtext("description") or "")
            if not title or not link.startswith("http"):
                continue
            out.append(_make_item(title, link, desc, source))
    except Exception:  # noqa: BLE001
        pass
    return out


def _parse_html_list(url: str, base_host: str, source: str) -> list[dict]:
    out: list[dict] = []
    seen: set[str] = set()
    try:
        raw_html = _fetch_text(url)
        soup = BeautifulSoup(raw_html, "html.parser")
        for a in soup.find_all("a", href=True):
            href = a["href"].strip()
            if not href.endswith(".htm") or "/chu-de/" in href:
                continue
            if not any(ch.isdigit() for ch in href[-20:]):
                continue
            title = _clean(a.get("title") or a.get_text(" ", strip=True) or "")
            if len(title) < 24:
                continue
            full_url = href if href.startswith("http") else (base_host.rstrip("/") + "/" + href.lstrip("/"))
            if full_url in seen:
                continue
            seen.add(full_url)
            desc = ""
            parent = a.find_parent(["div", "li", "article"])
            if parent:
                p_el = parent.find(["p", "div"], class_=re.compile(r"sapo|desc|summary", re.I))
                if p_el:
                    desc = _clean(p_el.get_text(" ", strip=True))[:220]
            out.append(_make_item(title, full_url, desc, source))
    except Exception:  # noqa: BLE001
        pass
    return out


def _timeline_search(keyword: str, host: str = XDCS, source: str = "Cổng Chính sách & Pháp luật") -> list[dict]:
    """Truy vấn endpoint /timeline/search.htm với khóa điều tiết 1,12s để không bị trùng cache CDN."""
    global _LAST_TIMELINE_TS
    ckey = f"tl:{host}:{keyword.lower()}"
    now = time.time()
    hit = _CACHE.get(ckey)
    if hit and now - hit[0] < _CACHE_TTL:
        return hit[1]
    with _TIMELINE_LOCK:
        now2 = time.time()
        hit2 = _CACHE.get(ckey)
        if hit2 and now2 - hit2[0] < _CACHE_TTL:
            return hit2[1]
        wait = 1.14 - (now2 - _LAST_TIMELINE_TS)
        if wait > 0:
            time.sleep(wait)
        url = f"{host}/timeline/search.htm?keywords={urllib.parse.quote(keyword)}&page=1"
        items = _parse_html_list(url, host, source)
        _LAST_TIMELINE_TS = time.time()
        if items:
            _CACHE[ckey] = (_LAST_TIMELINE_TS, items)
        return items


def _dedup(items: list[dict], limit: int = 40, sort_newest: bool = True) -> list[dict]:
    seen_u: set[str] = set()
    seen_t: set[str] = set()
    out: list[dict] = []
    for it in items:
        tk = fold_vi(it["title"])[:75]
        if it["url"] in seen_u or tk in seen_t:
            continue
        seen_u.add(it["url"])
        seen_t.add(tk)
        out.append(it)
    if sort_newest:
        out.sort(key=lambda x: (_date_sort_key(x.get("date", "")), 1 if x.get("full") else 0), reverse=True)
    return out[:limit]


def fetch_policies(kind: str = "new", query: str = "") -> list[dict]:
    """Lấy danh sách văn bản mới theo cơ quan (Đảng / Quốc hội / Chính phủ) hoặc tìm theo từ khoá."""
    q = (query or "").strip()
    cache_key = f"q:{q.lower()}" if q else f"k:{kind}"
    now = time.time()
    hit = _CACHE.get(cache_key)
    if hit and now - hit[0] < _CACHE_TTL:
        return hit[1]

    if q:
        items_main = _timeline_search(q, XDCS, "Cổng Chính sách & Pháp luật")
        items_full = _timeline_search(f"TOÀN VĂN {q}", XDCS, "Cổng Chính sách & Pháp luật") if len(q.split()) <= 2 and "toàn văn" not in q.lower() else []
        merged = _dedup(items_full + items_main, limit=38, sort_newest=False)
    elif kind == "party":
        # Văn bản mới của Đảng: Bộ Chính trị, Ban Bí thư, BCH Trung ương
        raw = (
            _timeline_search("Bộ Chính trị", XDCS, "Văn bản của Đảng")
            + _timeline_search("TOÀN VĂN Nghị quyết", XDCS, "Văn bản của Đảng")
            + _timeline_search("TOÀN VĂN Quy định", XDCS, "Văn bản của Đảng")
        )
        party_only = [x for x in raw if x["issuer"] == "party"]
        merged = _dedup(party_only or raw, limit=36, sort_newest=True)
    elif kind in ("na", "law"):
        # Quốc hội & Luật mới
        raw = (
            _timeline_search("TOÀN VĂN Luật", XDCS, "Quốc hội · Luật")
            + _timeline_search("Quốc hội", XDCS, "Quốc hội · UBTVQH")
        )
        if kind == "na":
            na_only = [x for x in raw if x["issuer"] == "na"]
            merged = _dedup(na_only or raw, limit=36, sort_newest=True)
        else:
            merged = _dedup(raw + _timeline_search("TOÀN VĂN Nghị định", XDCS, "Chính phủ"), limit=36, sort_newest=True)
    elif kind == "gov":
        # Chính phủ & Thủ tướng Chính phủ: Nghị định, Nghị quyết CP, Quyết định
        with ThreadPoolExecutor(max_workers=2) as ex:
            f_csm = ex.submit(_parse_html_list, f"{XDCS}/chinh-sach-moi.htm", XDCS, "Chính phủ · Chính sách mới")
            f_rss = ex.submit(_parse_rss, f"{XDCS}/home.rss", "Cổng Chính sách & Pháp luật")
            base = f_csm.result() + f_rss.result()
        nd = _timeline_search("TOÀN VĂN Nghị định", XDCS, "Chính phủ · Nghị định")
        gov_items = [x for x in (nd + base) if x["issuer"] == "gov"]
        merged = _dedup(gov_items, limit=36, sort_newest=True)
    elif kind == "res":
        raw = _timeline_search("TOÀN VĂN Nghị quyết", XDCS, "Cổng Chính sách & Pháp luật") + _timeline_search("Bộ Chính trị", XDCS, "Văn bản của Đảng")
        merged = _dedup(raw, limit=36, sort_newest=True)
    elif kind == "newpoints":
        csm = _parse_html_list(f"{XDCS}/chinh-sach-moi.htm", XDCS, "Chính sách mới")
        merged = _dedup(csm, limit=36, sort_newest=True)
    else:  # 'new' - tổng hợp mới nhất từ mọi nguồn
        with ThreadPoolExecutor(max_workers=2) as ex:
            f1 = ex.submit(_parse_html_list, f"{XDCS}/chinh-sach-moi.htm", XDCS, "Cổng Chính sách & Pháp luật")
            f2 = ex.submit(_parse_rss, f"{XDCS}/home.rss", "Cổng Chính sách & Pháp luật")
            merged = _dedup(f1.result() + f2.result(), limit=36, sort_newest=True)

    if merged:
        _CACHE[cache_key] = (now, merged)
    return merged


_SKIP_UTILITY_RE = re.compile(r"\b(tra cuu tuoi nghi huu|lich nghi tet|lich bay|gia xang|gia vang|ket qua xo so)\b")
_OFFICIAL_DOC_RE = re.compile(
    r"\b(toan van|nghi quyet|chi thi|ket luan|quy dinh|luat|bo luat|nghi dinh|thong tu|quyet dinh|thong bao so|cong dien)\b"
)


def is_autosync_eligible(item: dict, scope: str = "official") -> bool:
    """Lọc văn bản chính thống chất lượng cao để nạp tự động vào Kho sách (loại bỏ tin vặt / tiện ích cũ)."""
    title = item.get("title") or ""
    ft = fold_vi(title)
    if _SKIP_UTILITY_RE.search(ft):
        return False
    # Chỉ nhận văn bản mới (từ năm ngoái trở lại đây nếu URL có ngày tháng)
    yr, _, _ = _date_sort_key(item.get("date") or "")
    cur_yr = time.gmtime().tm_year
    if yr and yr < cur_yr - 1:
        return False
    if scope in ("full", "official") and re.search(r"\bdu thao\b", ft):
        return False
    if scope == "full":
        return bool(item.get("full"))
    if scope == "official":
        return bool(item.get("full") or item.get("code") or _OFFICIAL_DOC_RE.search(ft))
    return True


def fetch_autosync_candidates(sources: list[str], scope: str = "official") -> list[dict]:
    """Thu thập danh sách ứng viên văn bản mới của Đảng, Quốc hội, Chính phủ (xen kẽ công bằng giữa các nguồn)."""
    wanted = [s for s in ("party", "na", "gov") if s in (sources or ["party", "na", "gov"])]
    if not wanted:
        return []
    buckets: dict[str, list[dict]] = {}
    for src in wanted:
        raw = fetch_policies(kind=src)
        eligible = [it for it in raw if it.get("issuer") == src and is_autosync_eligible(it, scope=scope)]
        # Ưu tiên bản TOÀN VĂN & có số hiệu trong cùng ngày
        eligible.sort(
            key=lambda x: (_date_sort_key(x.get("date", "")), 1 if x.get("full") else 0, 1 if x.get("code") else 0),
            reverse=True,
        )
        buckets[src] = eligible

    # Xen kẽ đều Đảng -> Quốc hội -> Chính phủ để mỗi đợt đồng bộ đều bao quát đủ 3 cơ quan
    interleaved: list[dict] = []
    seen_urls: set[str] = set()
    max_len = max((len(v) for v in buckets.values()), default=0)
    for idx in range(max_len):
        for src in wanted:
            arr = buckets[src]
            if idx < len(arr) and arr[idx]["url"] not in seen_urls:
                seen_urls.add(arr[idx]["url"])
                interleaved.append(arr[idx])
    return interleaved
