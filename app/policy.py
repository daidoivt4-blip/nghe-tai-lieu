"""Cổng tra cứu trực tuyến Chính sách mới, Toàn văn Luật, Nghị định & Nghị quyết
từ Cổng Xây dựng chính sách, pháp luật - Chính phủ (xaydungchinhsach.chinhphu.vn) và Báo Chính phủ.
"""
from __future__ import annotations

import gzip
import html as html_lib
import re
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor

from bs4 import BeautifulSoup

_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "vi,en;q=0.8",
    "Accept-Encoding": "gzip",
}

_CACHE: dict[str, tuple[float, list[dict]]] = {}
_CACHE_TTL = 300.0  # 5 phút

_URL_DATE_RE = re.compile(r"-1\d{2}(\d{2})(0[1-9]|1[0-2])(0[1-9]|[12]\d|3[01])\d{5,}\.htm$")


def _fetch_text(url: str, timeout: int = 10) -> str:
    req = urllib.request.Request(url, headers=_HEADERS)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = r.read(450_000)
    if raw[:2] == b"\x1f\x8b":
        raw = gzip.decompress(raw)
    return raw.decode("utf-8", errors="ignore")


def _date_from_url(url: str) -> str:
    m = _URL_DATE_RE.search(url)
    if m:
        return f"{m.group(3)}/{m.group(2)}/20{m.group(1)}"
    return ""


def _clean(s: str) -> str:
    s = html_lib.unescape(re.sub(r"<[^>]+>", " ", s or ""))
    return re.sub(r"\s+", " ", s).strip()


def _badge_for(title: str) -> str:
    low = title.lower()
    if "toàn văn" in low:
        return "TOÀN VĂN"
    if "nghị quyết" in low:
        return "NGHỊ QUYẾT"
    if "luật" in low:
        return "LUẬT"
    if "nghị định" in low:
        return "NGHỊ ĐỊNH"
    if "thông tư" in low:
        return "THÔNG TƯ"
    if "điểm mới" in low or "chính sách mới" in low:
        return "CHÍNH SÁCH MỚI"
    return "VĂN BẢN"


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
            out.append({
                "title": title,
                "url": link,
                "desc": desc[:220],
                "date": _date_from_url(link),
                "source": source,
                "badge": _badge_for(title),
                "full": "toàn văn" in title.lower(),
            })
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
            # Tìm đoạn tóm tắt ngắn quanh thẻ a (nếu có)
            desc = ""
            parent = a.find_parent(["div", "li", "article"])
            if parent:
                p_el = parent.find(["p", "div"], class_=re.compile(r"sapo|desc|summary", re.I))
                if p_el:
                    desc = _clean(p_el.get_text(" ", strip=True))[:220]
            out.append({
                "title": title,
                "url": full_url,
                "desc": desc,
                "date": _date_from_url(full_url),
                "source": source,
                "badge": _badge_for(title),
                "full": "toàn văn" in title.lower(),
            })
    except Exception:  # noqa: BLE001
        pass
    return out


def _dedup(items: list[dict], limit: int = 35) -> list[dict]:
    seen_u: set[str] = set()
    seen_t: set[str] = set()
    out: list[dict] = []
    for it in items:
        tk = it["title"].lower()[:75]
        if it["url"] in seen_u or tk in seen_t:
            continue
        seen_u.add(it["url"])
        seen_t.add(tk)
        out.append(it)
        if len(out) >= limit:
            break
    return out


def fetch_policies(kind: str = "new", query: str = "") -> list[dict]:
    """Lấy danh sách chính sách, luật, nghị định, nghị quyết mới hoặc tìm theo từ khoá."""
    q = (query or "").strip()
    cache_key = f"q:{q.lower()}" if q else f"k:{kind}"
    now = time.time()
    hit = _CACHE.get(cache_key)
    if hit and now - hit[0] < _CACHE_TTL:
        return hit[1]

    XDCS = "https://xaydungchinhsach.chinhphu.vn"
    BCP = "https://baochinhphu.vn"

    if q:
        kw = urllib.parse.quote(q)
        kw_full = urllib.parse.quote(f"TOÀN VĂN {q}") if "toàn văn" not in q.lower() else kw
        urls = [
            (f"{XDCS}/tim-kiem.htm?keywords={kw_full}", XDCS, "Cổng Chính sách & Pháp luật"),
            (f"{XDCS}/tim-kiem.htm?keywords={kw}", XDCS, "Cổng Chính sách & Pháp luật"),
            (f"{BCP}/tim-kiem.htm?keywords={kw}", BCP, "Báo Chính phủ"),
        ]
        with ThreadPoolExecutor(max_workers=3) as ex:
            lists = list(ex.map(lambda args: _parse_html_list(*args), urls))
        merged = _dedup(lists[0] + lists[1] + lists[2], limit=36)
    elif kind == "law":
        with ThreadPoolExecutor(max_workers=3) as ex:
            f_rss = ex.submit(_parse_rss, f"{XDCS}/home.rss", "Cổng Chính sách & Pháp luật")
            f_luat = ex.submit(_parse_html_list, f"{XDCS}/tim-kiem.htm?keywords={urllib.parse.quote('TOÀN VĂN Luật')}", XDCS, "Cổng Chính sách & Pháp luật")
            f_nd = ex.submit(_parse_html_list, f"{XDCS}/tim-kiem.htm?keywords={urllib.parse.quote('TOÀN VĂN Nghị định')}", XDCS, "Cổng Chính sách & Pháp luật")
            rss_full = [x for x in f_rss.result() if x["full"] or x["badge"] in ("LUẬT", "NGHỊ ĐỊNH", "THÔNG TƯ")]
            merged = _dedup(rss_full + f_luat.result() + f_nd.result(), limit=36)
    elif kind == "res":
        with ThreadPoolExecutor(max_workers=2) as ex:
            f1 = ex.submit(_parse_html_list, f"{XDCS}/tim-kiem.htm?keywords={urllib.parse.quote('TOÀN VĂN Nghị quyết')}", XDCS, "Cổng Chính sách & Pháp luật")
            f2 = ex.submit(_parse_html_list, f"{XDCS}/tim-kiem.htm?keywords={urllib.parse.quote('Nghị quyết Bộ Chính trị Chính phủ Quốc hội')}", XDCS, "Cổng Chính sách & Pháp luật")
            merged = _dedup(f1.result() + f2.result(), limit=36)
    elif kind == "newpoints":
        with ThreadPoolExecutor(max_workers=2) as ex:
            f1 = ex.submit(_parse_html_list, f"{XDCS}/chinh-sach-moi.htm", XDCS, "Cổng Chính sách & Pháp luật")
            f2 = ex.submit(_parse_html_list, f"{XDCS}/tim-kiem.htm?keywords={urllib.parse.quote('điểm mới có hiệu lực')}", XDCS, "Cổng Chính sách & Pháp luật")
            merged = _dedup(f1.result() + f2.result(), limit=36)
    else:  # 'new'
        with ThreadPoolExecutor(max_workers=2) as ex:
            f1 = ex.submit(_parse_html_list, f"{XDCS}/chinh-sach-moi.htm", XDCS, "Cổng Chính sách & Pháp luật")
            f2 = ex.submit(_parse_rss, f"{XDCS}/home.rss", "Cổng Chính sách & Pháp luật")
            merged = _dedup(f1.result() + f2.result(), limit=36)

    if merged:
        _CACHE[cache_key] = (now, merged)
    return merged
