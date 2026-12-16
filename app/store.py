"""Kho lưu thư viện trên máy chủ để đồng bộ giữa máy tính và điện thoại.

- Chạy trên máy tính: lưu ở thư mục ./data (bền vững).
- Chạy trên Hugging Face Spaces (ổ đĩa bị xoá khi khởi động lại): tự sao lưu vào một
  Dataset riêng tư trên Hugging Face (biến môi trường HF_TOKEN + HF_DATASET).
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import threading
import time
import unicodedata
from pathlib import Path

from . import speechnorm

log = logging.getLogger("store")

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("DATA_DIR") or (ROOT / "data"))
HF_TOKEN = os.environ.get("HF_TOKEN", "").strip()
HF_DATASET = os.environ.get("HF_DATASET", "").strip()
GH_TOKEN = (os.environ.get("GH_STORE_TOKEN") or os.environ.get("GITHUB_TOKEN") or "").strip()
GH_REPO = os.environ.get("GH_STORE_REPO", "").strip()  # ví dụ "ten-tai-khoan/nghe-tai-lieu-data" (riêng tư)


class _GitHubBackend:
    """Lưu thư viện vào một kho GitHub riêng tư (miễn phí, bền vững) qua GitHub API."""

    def __init__(self, token: str, repo: str):
        self.token, self.repo = token, repo
        self.shas: dict[str, str] = {}

    def _req(self, method: str, path: str, body: dict | None = None, raw: bool = False):
        import urllib.error
        import urllib.request

        url = f"https://api.github.com/repos/{self.repo}/contents/{path}"
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(url, data=data, method=method, headers={
            "Authorization": f"Bearer {self.token}", "User-Agent": "nghe-tai-lieu",
            "Accept": "application/vnd.github.raw" if raw else "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        })
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as e:
            return e.code, e.read()

    @staticmethod
    def remote_path(local: str) -> str:
        return local + ".gz" if local.startswith("docs/") else local

    def _sha(self, rpath: str) -> str | None:
        if rpath in self.shas:
            return self.shas[rpath]
        st, body = self._req("GET", rpath)
        if st == 200:
            self.shas[rpath] = json.loads(body)["sha"]
            return self.shas[rpath]
        return None

    def download(self, local: str, dest: Path) -> bool:
        import gzip

        rpath = self.remote_path(local)
        st, body = self._req("GET", rpath, raw=True)
        if st != 200:
            return False
        if rpath.endswith(".gz"):
            body = gzip.decompress(body)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(body)
        return True

    def upload(self, local: str, src: Path) -> None:
        import base64
        import gzip

        rpath = self.remote_path(local)
        content = src.read_bytes()
        if rpath.endswith(".gz"):
            content = gzip.compress(content, 6)
        body = {"message": f"Cập nhật {local}", "content": base64.b64encode(content).decode()}
        sha = self._sha(rpath)
        if sha:
            body["sha"] = sha
        st, resp = self._req("PUT", rpath, body)
        if st == 409 or st == 422:  # sha cũ -> lấy lại rồi thử lại
            self.shas.pop(rpath, None)
            sha = self._sha(rpath)
            if sha:
                body["sha"] = sha
            st, resp = self._req("PUT", rpath, body)
        if st not in (200, 201):
            raise RuntimeError(f"GitHub {st}: {resp[:200]!r}")
        self.shas[rpath] = json.loads(resp)["content"]["sha"]

    def delete(self, local: str) -> None:
        rpath = self.remote_path(local)
        sha = self._sha(rpath)
        if not sha:
            return
        st, resp = self._req("DELETE", rpath, {"message": f"Xoá {local}", "sha": sha})
        if st not in (200, 404):
            raise RuntimeError(f"GitHub {st}: {resp[:200]!r}")
        self.shas.pop(rpath, None)

META_FIELDS = (
    "id", "title", "ext", "added", "chars", "segCount", "pos", "finished",
    "updated", "opened", "cat", "fav", "bookmarks",
)

_LAW_RE = re.compile(
    r"\b(nghị quyết|nghị định|luật|bộ luật|thông tư|quyết định|chỉ thị|kết luận|hiến pháp|pháp lệnh|quy chế|quy định|nq[-/]|nđ[-/]|qđ[-/]|tt[-/])\b",
    re.I,
)
_STUDY_RE = re.compile(
    r"\b(ôn thi|ôn tập|câu hỏi|bộ\s*\d+\s*câu|đề cương|bài giảng|giáo trình|chuyên đề|bài tập|trắc nghiệm|lý luận|tài liệu học)\b",
    re.I,
)
_BOOK_RE = re.compile(r"\b(sách|tiểu thuyết|truyện|hồi ký|tuyển tập|tập\s+\d)\b", re.I)


_LAW_FOLD_RE = re.compile(
    r"\b(nghi quyet|nghi dinh|bo luat|thong tu|quyet dinh|chi thi|ket luan|hien phap|phap lenh|quy che)\b",
    re.I,
)
_STUDY_FOLD_RE = re.compile(
    r"\b(on thi|on tap|cau hoi|bo\s*\d+\s*cau|de cuong|bai giang|giao trinh|chuyen de|bai tap|trac nghiem)\b",
    re.I,
)


def _fold_vi(s: str) -> str:
    nfd = unicodedata.normalize("NFD", s or "")
    return "".join(c for c in nfd if unicodedata.category(c) != "Mn").replace("đ", "d").replace("Đ", "d").lower()


def auto_category(title: str, ext: str = "", chars: int = 0) -> str:
    t = (title or "").strip()
    ft = _fold_vi(t)
    e = (ext or "").lower().lstrip(".")
    if _LAW_RE.search(t) or _LAW_FOLD_RE.search(ft):
        return "law"
    if _STUDY_RE.search(t) or _STUDY_FOLD_RE.search(ft):
        return "study"
    if e in ("epub", "fb2") or chars >= 120_000 or _BOOK_RE.search(t):
        return "book"
    return "article"


def _clean_bookmarks(raw) -> list[dict]:
    if not isinstance(raw, list):
        return []
    out: list[dict] = []
    seen: set[int] = set()
    for item in raw[:200]:
        if not isinstance(item, dict):
            continue
        try:
            seg = max(0, int(item.get("seg", 0)))
        except (TypeError, ValueError):
            continue
        if seg in seen:
            continue
        seen.add(seg)
        out.append({
            "seg": seg,
            "note": str(item.get("note") or "").strip()[:240],
            "t": str(item.get("t") or "").strip()[:240],
            "at": int(item.get("at") or int(time.time() * 1000)),
        })
    out.sort(key=lambda x: x["seg"])
    return out


class Store:
    def __init__(self) -> None:
        self.lock = threading.RLock()
        self.docs_dir = DATA_DIR / "docs"
        self.lib_path = DATA_DIR / "library.json"
        self.settings_path = DATA_DIR / "settings.json"
        self.library: dict[str, dict] = {}
        self.settings: dict = {"custom_abbr": {}}
        self.dirty_files: set[str] = set()     # đường dẫn tương đối cần đẩy lên kho từ xa
        self.deleted_files: set[str] = set()
        self.urgent = False
        self.last_push = 0.0
        self.remote_ok = False
        self.gh: _GitHubBackend | None = None

    # ------------------------------------------------------------------ khởi động
    def init(self) -> None:
        self.docs_dir.mkdir(parents=True, exist_ok=True)
        if GH_TOKEN and GH_REPO:
            gh = _GitHubBackend(GH_TOKEN, GH_REPO)
            try:
                st, _ = gh._req("GET", "")
                if st in (200, 404):  # 404 = kho rỗng
                    gh.download("library.json", self.lib_path)
                    gh.download("settings.json", self.settings_path)
                    self.gh, self.remote_ok = gh, True
                    log.info("Đã kết nối kho GitHub %s", GH_REPO)
                else:
                    log.error("Không truy cập được kho GitHub %s (mã %s)", GH_REPO, st)
            except Exception as e:  # noqa: BLE001
                log.error("Lỗi kết nối GitHub: %s", e)
        if HF_TOKEN and HF_DATASET and not self.remote_ok:
            try:
                from huggingface_hub import HfApi, snapshot_download

                api = HfApi(token=HF_TOKEN)
                api.create_repo(HF_DATASET, repo_type="dataset", private=True, exist_ok=True)
                snapshot_download(HF_DATASET, repo_type="dataset", local_dir=str(DATA_DIR), token=HF_TOKEN)
                self.remote_ok = True
                log.info("Đã tải thư viện từ Dataset %s", HF_DATASET)
            except Exception as e:  # noqa: BLE001
                log.error("Không kết nối được Dataset %s: %s", HF_DATASET, e)
        if self.lib_path.exists():
            try:
                data = json.loads(self.lib_path.read_text("utf-8"))
                for d in data.get("docs", []):
                    if "id" not in d:
                        continue
                    if not d.get("cat"):
                        d["cat"] = auto_category(d.get("title", ""), d.get("ext", ""), int(d.get("chars") or 0))
                    d["fav"] = bool(d.get("fav", False))
                    d["bookmarks"] = _clean_bookmarks(d.get("bookmarks"))
                    self.library[d["id"]] = d
            except Exception as e:  # noqa: BLE001
                log.error("library.json lỗi: %s", e)
        if self.settings_path.exists():
            try:
                self.settings = json.loads(self.settings_path.read_text("utf-8")) or {}
            except Exception as e:  # noqa: BLE001
                log.error("settings.json lỗi: %s", e)
        speechnorm.set_custom_abbr(self.settings.get("custom_abbr") or {})
        log.info("Thư viện: %d tài liệu (%s)", len(self.library), DATA_DIR)

    @property
    def persistent(self) -> bool:
        return self.remote_ok or not (os.environ.get("SPACE_ID") or os.environ.get("RENDER"))

    # ------------------------------------------------------------------ đọc/ghi
    def _write_library(self) -> None:
        tmp = self.lib_path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"docs": list(self.library.values())}, ensure_ascii=False), "utf-8")
        tmp.replace(self.lib_path)
        self.dirty_files.add("library.json")

    def list(self) -> list[dict]:
        with self.lock:
            return sorted(self.library.values(), key=lambda d: d.get("opened") or d.get("added") or 0, reverse=True)

    def get_meta(self, doc_id: str) -> dict | None:
        return self.library.get(doc_id)

    def get_content(self, doc_id: str) -> dict | None:
        p = self.docs_dir / f"{_safe(doc_id)}.json"
        if not p.exists() and self.gh and doc_id in self.library:
            try:
                self.gh.download(f"docs/{p.name}", p)  # tải lại từ kho GitHub khi máy chủ vừa khởi động
            except Exception as e:  # noqa: BLE001
                log.warning("Tải tài liệu từ GitHub lỗi: %s", e)
        if not p.exists():
            return None
        return json.loads(p.read_text("utf-8"))

    def add(self, meta: dict, content: dict) -> dict:
        meta = {k: meta.get(k) for k in META_FIELDS}
        meta["updated"] = meta.get("updated") or int(time.time() * 1000)
        if not meta.get("cat"):
            meta["cat"] = auto_category(meta.get("title", ""), meta.get("ext", ""), int(meta.get("chars") or 0))
        meta["fav"] = bool(meta.get("fav", False))
        meta["bookmarks"] = _clean_bookmarks(meta.get("bookmarks"))
        with self.lock:
            p = self.docs_dir / f"{_safe(meta['id'])}.json"
            p.write_text(json.dumps(content, ensure_ascii=False, separators=(",", ":")), "utf-8")
            self.library[meta["id"]] = meta
            self._write_library()
            self.dirty_files.add(f"docs/{p.name}")
            self.deleted_files.discard(f"docs/{p.name}")
            self.urgent = True
        return meta

    def update(self, doc_id: str, fields: dict) -> dict | None:
        with self.lock:
            meta = self.library.get(doc_id)
            if not meta:
                return None
            upd = int(fields.get("updated") or time.time() * 1000)
            if upd < (meta.get("updated") or 0):
                return meta  # dữ liệu cũ hơn -> bỏ qua (thiết bị khác đã cập nhật mới hơn)
            for k in ("pos", "finished", "opened", "title", "cat", "fav"):
                if k in fields and fields[k] is not None:
                    meta[k] = fields[k]
            if "bookmarks" in fields and fields["bookmarks"] is not None:
                meta["bookmarks"] = _clean_bookmarks(fields["bookmarks"])
            meta["updated"] = upd
            self._write_library()
            return meta

    def get_pronounce(self) -> dict[str, str]:
        return speechnorm.get_custom_abbr()

    def set_pronounce(self, mapping: dict[str, str]) -> dict[str, str]:
        with self.lock:
            cleaned = speechnorm.set_custom_abbr(mapping)
            self.settings["custom_abbr"] = cleaned
            self._write_settings()
            self.urgent = True
            return cleaned

    def _write_settings(self) -> None:
        tmp = self.settings_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.settings, ensure_ascii=False), "utf-8")
        tmp.replace(self.settings_path)
        self.dirty_files.add("settings.json")

    def get_stats(self) -> dict:
        with self.lock:
            days = self.settings.get("listen_days") or {}
            goal = int(self.settings.get("goal_min") or 30)
            return {"goal_min": max(5, min(480, goal)), "days": dict(days)}

    def update_stats(self, day: str | None = None, add_sec: int = 0, goal_min: int | None = None) -> dict:
        with self.lock:
            days: dict[str, int] = dict(self.settings.get("listen_days") or {})
            changed = False
            if day and re.fullmatch(r"\d{4}-\d{2}-\d{2}", day) and add_sec > 0:
                days[day] = min(86400, int(days.get(day) or 0) + min(600, int(add_sec)))
                # Giữ 180 ngày gần nhất để file gọn nhẹ
                if len(days) > 180:
                    for old_k in sorted(days.keys())[:-180]:
                        days.pop(old_k, None)
                self.settings["listen_days"] = days
                changed = True
            if goal_min is not None:
                self.settings["goal_min"] = max(5, min(480, int(goal_min)))
                changed = True
            if changed:
                self._write_settings()
            return {"goal_min": int(self.settings.get("goal_min") or 30), "days": dict(days)}

    def delete(self, doc_id: str) -> bool:
        with self.lock:
            if doc_id not in self.library:
                return False
            self.library.pop(doc_id)
            p = self.docs_dir / f"{_safe(doc_id)}.json"
            try:
                p.unlink()
            except OSError:
                pass
            self._write_library()
            self.deleted_files.add(f"docs/{p.name}")
            self.dirty_files.discard(f"docs/{p.name}")
            self.urgent = True
            return True

    # ------------------------------------------------------------------ sao lưu lên HF
    def _push(self) -> None:
        with self.lock:
            add = [f for f in self.dirty_files if (DATA_DIR / f).exists()]
            dele = list(self.deleted_files)
            self.dirty_files.clear()
            self.deleted_files.clear()
            self.urgent = False
        if not add and not dele:
            return
        try:
            if self.gh:
                # tài liệu trước, danh mục thư viện sau cùng
                for f in sorted(add, key=lambda x: x == "library.json"):
                    self.gh.upload(f, DATA_DIR / f)
                for f in dele:
                    self.gh.delete(f)
            else:
                from huggingface_hub import CommitOperationAdd, CommitOperationDelete, HfApi

                ops = [CommitOperationAdd(path_in_repo=f, path_or_fileobj=str(DATA_DIR / f)) for f in add]
                ops += [CommitOperationDelete(path_in_repo=f) for f in dele]
                HfApi(token=HF_TOKEN).create_commit(HF_DATASET, repo_type="dataset", operations=ops,
                                                    commit_message="Cập nhật thư viện")
            self.last_push = time.time()
        except Exception as e:  # noqa: BLE001
            log.warning("Sao lưu thư viện lỗi (sẽ thử lại): %s", e)
            with self.lock:
                self.dirty_files.update(add)
                self.deleted_files.update(d for d in dele if not (DATA_DIR / d).exists())

    async def sync_loop(self) -> None:
        if not self.remote_ok:
            return
        while True:
            await asyncio.sleep(5)
            due = self.urgent or (self.dirty_files and time.time() - self.last_push > 60)
            if due:
                await asyncio.to_thread(self._push)

    def flush(self) -> None:
        if self.remote_ok and (self.dirty_files or self.deleted_files):
            self._push()


def _safe(doc_id: str) -> str:
    return "".join(ch for ch in doc_id if ch.isalnum() or ch in "-_")[:80]


store = Store()
