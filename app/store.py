"""Kho lưu thư viện trên máy chủ để đồng bộ giữa máy tính và điện thoại.

- Chạy trên máy tính: lưu ở thư mục ./data (bền vững).
- Chạy trên Hugging Face Spaces (ổ đĩa bị xoá khi khởi động lại): tự sao lưu vào một
  Dataset riêng tư trên Hugging Face (biến môi trường HF_TOKEN + HF_DATASET).
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import os
import re
import threading
import time
import unicodedata
from pathlib import Path

from . import catalog, speechnorm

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
        return local + ".gz" if (local.startswith("docs/") or "/docs/" in local) else local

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
    "updated", "opened", "cat", "cat_manual", "fav", "bookmarks",
    "series", "series_manual", "vol", "code", "sub", "dtype", "cver",
    "auto_added", "issuer", "src_url",
)

DEFAULT_AUTO_POLICY: dict = {
    "enabled": True,
    "sources": ["party", "na", "gov"],  # Đảng, Quốc hội, Chính phủ
    "scope": "official",                # 'full' | 'official' | 'all'
    "interval_hours": 6,
    "max_per_sync": 3,
    "auto_group_series": True,
    "last_check": 0,
    "last_added_count": 0,
    "last_added_titles": [],
    "seen_urls": [],
}


def _fold_vi(s: str) -> str:
    return catalog.fold_vi(s)


def auto_category(title: str, ext: str = "", chars: int = 0) -> str:
    return catalog.auto_category(title, ext, chars)


def _clean_bookmarks(raw) -> list[dict]:
    if not isinstance(raw, list):
        return []
    out: list[dict] = []
    seen: set[int] = set()
    valid_colors = {"yellow", "blue", "green", "red"}
    for item in raw[:300]:
        if not isinstance(item, dict):
            continue
        try:
            seg = max(0, int(item.get("seg", 0)))
        except (TypeError, ValueError):
            continue
        if seg in seen:
            continue
        seen.add(seg)
        col = str(item.get("color") or "yellow").strip().lower()
        out.append({
            "seg": seg,
            "color": col if col in valid_colors else "yellow",
            "note": str(item.get("note") or "").strip()[:240],
            "t": str(item.get("t") or "").strip()[:240],
            "at": int(item.get("at") or int(time.time() * 1000)),
        })
    out.sort(key=lambda x: x["seg"])
    return out


class Store:
    def __init__(self, rel_prefix: str = "", parent: Store | None = None) -> None:
        self.rel_prefix = rel_prefix  # "" cho chủ sở hữu, "spaces/u_xxx/" cho tài khoản độc lập của người khác
        self.parent = parent
        self.base_dir = (DATA_DIR / rel_prefix.rstrip("/")) if rel_prefix else DATA_DIR
        self.lock = threading.RLock()
        self.docs_dir = self.base_dir / "docs"
        self.lib_path = self.base_dir / "library.json"
        self.settings_path = self.base_dir / "settings.json"
        self.spaces_index_path = DATA_DIR / "spaces_index.json"
        self.library: dict[str, dict] = {}
        self.settings: dict = {"custom_abbr": {}}
        self.spaces_index: dict[str, dict] = {}
        self.spaces: dict[str, Store] = {}
        self.dirty_files: set[str] = set()     # đường dẫn tương đối cần đẩy lên kho từ xa
        self.deleted_files: set[str] = set()
        self.urgent = False
        self.last_push = 0.0
        self.remote_ok = False
        self.gh: _GitHubBackend | None = None

    @property
    def _root(self) -> Store:
        return self.parent or self

    def _rpath(self, sub: str) -> str:
        return f"{self.rel_prefix}{sub}"

    def _queue_dirty(self, sub: str, urgent: bool = False) -> None:
        r = self._root
        rp = self._rpath(sub)
        with r.lock:
            r.dirty_files.add(rp)
            r.deleted_files.discard(rp)
            if urgent:
                r.urgent = True

    def _queue_deleted(self, sub: str) -> None:
        r = self._root
        rp = self._rpath(sub)
        with r.lock:
            r.deleted_files.add(rp)
            r.dirty_files.discard(rp)
            r.urgent = True

    # ------------------------------------------------------------------ khởi động
    def init(self) -> None:
        from concurrent.futures import ThreadPoolExecutor

        self.docs_dir.mkdir(parents=True, exist_ok=True)
        if GH_TOKEN and GH_REPO:
            gh = _GitHubBackend(GH_TOKEN, GH_REPO)
            try:
                with ThreadPoolExecutor(max_workers=3) as ex:
                    f_lib = ex.submit(gh.download, "library.json", self.lib_path)
                    f_set = ex.submit(gh.download, "settings.json", self.settings_path)
                    f_spc = ex.submit(gh.download, "spaces_index.json", self.spaces_index_path)
                    ok_lib, ok_set, _ = f_lib.result(), f_set.result(), f_spc.result()
                if ok_lib or ok_set:
                    self.gh, self.remote_ok = gh, True
                    log.info("Đã kết nối kho GitHub %s", GH_REPO)
                else:
                    st, _ = gh._req("GET", "")
                    if st in (200, 404):
                        self.gh, self.remote_ok = gh, True
                        log.info("Đã kết nối kho GitHub rỗng %s", GH_REPO)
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
        self._load_disk_files()
        if self.spaces_index_path.exists():
            try:
                self.spaces_index = json.loads(self.spaces_index_path.read_text("utf-8")) or {}
            except Exception as e:  # noqa: BLE001
                log.error("spaces_index.json lỗi: %s", e)
        speechnorm.set_custom_abbr(self.settings.get("custom_abbr") or {})
        log.info("Thư viện: %d tài liệu (%s)", len(self.library), DATA_DIR)

    def _load_disk_files(self) -> None:
        if self.lib_path.exists():
            try:
                data = json.loads(self.lib_path.read_text("utf-8"))
                for d in data.get("docs", []):
                    if "id" not in d:
                        continue
                    if not d.get("cat") or not d.get("sub") or not d.get("dtype"):
                        d = catalog.catalog_document(d, content=None, auto_retitle=False)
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

    def init_subspace(self) -> None:
        """Khởi tạo không gian lưu trữ riêng hoàn toàn cho 1 người dùng độc lập."""
        self.docs_dir.mkdir(parents=True, exist_ok=True)
        gh = self._root.gh
        if gh and not self.lib_path.exists():
            try:
                gh.download(self._rpath("library.json"), self.lib_path)
                gh.download(self._rpath("settings.json"), self.settings_path)
            except Exception:  # noqa: BLE001
                pass
        self._load_disk_files()

    # ------------------------------------------------------------------ quản lý tài khoản riêng của người dùng khác
    @staticmethod
    def _norm_username(username: str) -> str:
        return re.sub(r"[^a-z0-9_.-]+", "", _fold_vi(username or "").strip())[:32]

    def _write_spaces_index(self) -> None:
        tmp = self.spaces_index_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.spaces_index, ensure_ascii=False), "utf-8")
        tmp.replace(self.spaces_index_path)
        self._queue_dirty("spaces_index.json", urgent=True)

    def register_space(self, username: str, password: str) -> dict:
        key = self._norm_username(username)
        if len(key) < 3:
            raise ValueError("Tên tài khoản cần có ít nhất 3 chữ cái hoặc chữ số")
        if len(password or "") < 4:
            raise ValueError("Mật khẩu cần có ít nhất 4 ký tự")
        with self.lock:
            if key in self.spaces_index:
                raise ValueError("Tên tài khoản này đã có người dùng, hãy chọn tên khác")
            uid = "u_" + hashlib.sha256(f"{key}:{os.urandom(8).hex()}".encode()).hexdigest()[:14]
            salt = os.urandom(12).hex()
            pw_hash = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), 60_000).hex()
            rec = {
                "uid": uid,
                "key": key,
                "name": (username or "").strip()[:40] or key,
                "salt": salt,
                "hash": pw_hash,
                "created": int(time.time() * 1000),
            }
            self.spaces_index[key] = rec
            self._write_spaces_index()
        self.get_space(uid)
        return rec

    def authenticate_space(self, username: str, password: str) -> dict | None:
        key = self._norm_username(username)
        with self.lock:
            rec = self.spaces_index.get(key)
        if not rec or not password:
            return None
        calc = hashlib.pbkdf2_hmac("sha256", password.encode(), rec["salt"].encode(), 60_000).hex()
        return rec if hmac.compare_digest(calc, rec["hash"]) else None

    def space_by_uid(self, uid: str) -> dict | None:
        with self.lock:
            for rec in self.spaces_index.values():
                if rec.get("uid") == uid:
                    return rec
        return None

    def get_space(self, uid: str) -> Store:
        safe_uid = _safe(uid)
        with self.lock:
            sp = self.spaces.get(safe_uid)
            if sp is not None:
                return sp
        sp = Store(rel_prefix=f"spaces/{safe_uid}/", parent=self)
        sp.init_subspace()
        with self.lock:
            existing = self.spaces.get(safe_uid)
            if existing is not None:
                return existing
            self.spaces[safe_uid] = sp
            return sp

    @property
    def persistent(self) -> bool:
        r = self._root
        return r.remote_ok or not (os.environ.get("SPACE_ID") or os.environ.get("RENDER"))

    # ------------------------------------------------------------------ đọc/ghi
    def _write_library(self) -> None:
        self.base_dir.mkdir(parents=True, exist_ok=True)
        tmp = self.lib_path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"docs": list(self.library.values())}, ensure_ascii=False), "utf-8")
        tmp.replace(self.lib_path)
        self._queue_dirty("library.json")

    def list(self) -> list[dict]:
        with self.lock:
            return sorted(self.library.values(), key=lambda d: d.get("opened") or d.get("added") or 0, reverse=True)

    def get_meta(self, doc_id: str) -> dict | None:
        return self.library.get(doc_id)

    def get_content(self, doc_id: str) -> dict | None:
        p = self.docs_dir / f"{_safe(doc_id)}.json"
        gh = self._root.gh
        if not p.exists() and gh and doc_id in self.library:
            try:
                gh.download(self._rpath(f"docs/{p.name}"), p)
            except Exception as e:  # noqa: BLE001
                log.warning("Tải tài liệu từ GitHub lỗi: %s", e)
        if not p.exists():
            return None
        return json.loads(p.read_text("utf-8"))

    def add(self, meta: dict, content: dict) -> dict:
        repaired, did_repair = catalog.repair_stored_content(content)
        if did_repair:
            content = {"paragraphs": repaired["paragraphs"], "chapters": repaired["chapters"]}
        meta = {k: meta.get(k) for k in META_FIELDS}
        now_ms = int(time.time() * 1000)
        meta["updated"] = meta.get("updated") or now_ms
        meta["cver"] = int(meta.get("cver") or now_ms)
        if did_repair:
            meta["chars"] = repaired["chars"]
            meta["segCount"] = sum(len(p.get("s") or []) for p in content["paragraphs"])
        meta = catalog.catalog_document(meta, content, auto_retitle=True)
        meta = {k: meta.get(k) for k in META_FIELDS}
        meta["fav"] = bool(meta.get("fav", False))
        meta["vol"] = int(meta.get("vol") or 0)
        meta["bookmarks"] = _clean_bookmarks(meta.get("bookmarks"))
        with self.lock:
            self.docs_dir.mkdir(parents=True, exist_ok=True)
            p = self.docs_dir / f"{_safe(meta['id'])}.json"
            p.write_text(json.dumps(content, ensure_ascii=False, separators=(",", ":")), "utf-8")
            self.library[meta["id"]] = meta
            self._write_library()
            self._queue_dirty(f"docs/{p.name}", urgent=True)
        return meta

    def update(self, doc_id: str, fields: dict) -> dict | None:
        with self.lock:
            meta = self.library.get(doc_id)
            if not meta:
                return None
            upd = int(fields.get("updated") or time.time() * 1000)
            if upd < (meta.get("updated") or 0):
                return meta  # dữ liệu cũ hơn -> bỏ qua (thiết bị khác đã cập nhật mới hơn)
            for k in ("pos", "finished", "opened", "title", "cat", "fav", "sub", "code", "dtype"):
                if k in fields and fields[k] is not None:
                    meta[k] = fields[k]
            if "cat_manual" in fields and fields["cat_manual"] is not None:
                meta["cat_manual"] = bool(fields["cat_manual"])
            elif "cat" in fields and fields["cat"] is not None:
                meta["cat_manual"] = True
            if "series" in fields and fields["series"] is not None:
                meta["series"] = str(fields["series"]).strip()[:120]
                meta["series_manual"] = bool(fields.get("series_manual", True))
            if "vol" in fields and fields["vol"] is not None:
                try:
                    meta["vol"] = max(0, min(999, int(fields["vol"])))
                except (TypeError, ValueError):
                    pass
            if "bookmarks" in fields and fields["bookmarks"] is not None:
                meta["bookmarks"] = _clean_bookmarks(fields["bookmarks"])
            meta["updated"] = upd
            self._write_library()
            return meta

    def organize_library(self, deduplicate: bool = False) -> dict:
        """Chuẩn hóa toàn bộ Kho sách: sửa font cũ TCVN3/VNI, nhận diện Bộ sách & số tập, phân tủ khoa học và gộp bản trùng."""
        repaired_cnt = 0
        catalog_cnt = 0
        merged_dups = 0
        now_ms = int(time.time() * 1000)

        with self.lock:
            doc_ids = list(self.library.keys())

        for doc_id in doc_ids:
            meta = self.get_meta(doc_id)
            if not meta:
                continue
            content = self.get_content(doc_id)
            new_content = content
            did_repair = False
            if content:
                repaired, did_repair = catalog.repair_stored_content(content)
                if did_repair:
                    new_content = {"paragraphs": repaired["paragraphs"], "chapters": repaired["chapters"]}

            enriched = catalog.catalog_document(meta, new_content, auto_retitle=True)
            new_meta = {k: enriched.get(k) for k in META_FIELDS}
            new_meta["fav"] = bool(meta.get("fav", False))
            new_meta["bookmarks"] = _clean_bookmarks(meta.get("bookmarks"))
            new_meta["vol"] = int(new_meta.get("vol") or 0)

            if did_repair and new_content:
                repaired_cnt += 1
                new_meta["chars"] = sum(sum(len(s) for s in (p.get("s") or [])) for p in new_content["paragraphs"])
                new_meta["segCount"] = sum(len(p.get("s") or []) for p in new_content["paragraphs"])
                new_meta["pos"] = min(int(meta.get("pos") or 0), max(0, new_meta["segCount"] - 1))
                new_meta["cver"] = now_ms

            meta_changed = any(
                new_meta.get(k) != meta.get(k)
                for k in ("title", "cat", "series", "vol", "code", "sub", "dtype", "chars", "segCount", "cver")
            )
            if did_repair or meta_changed:
                if meta_changed:
                    catalog_cnt += 1
                new_meta["updated"] = now_ms
                with self.lock:
                    if did_repair and new_content:
                        p = self.docs_dir / f"{_safe(doc_id)}.json"
                        p.write_text(json.dumps(new_content, ensure_ascii=False, separators=(",", ":")), "utf-8")
                        self._queue_dirty(f"docs/{p.name}")
                    self.library[doc_id] = new_meta

        # Phát hiện bản tải trùng (cùng tên chuẩn + định dạng + độ dài chênh < 3%)
        dup_groups: dict[tuple[str, str], list[dict]] = {}
        with self.lock:
            for d in self.library.values():
                key = (_fold_vi(d.get("title") or "").strip(), str(d.get("ext") or "").lower())
                if key[0]:
                    dup_groups.setdefault(key, []).append(d)

        dup_candidates = 0
        to_remove: list[str] = []
        for grp in dup_groups.values():
            if len(grp) < 2:
                continue
            # Sắp xếp giữ lại bản có nhiều đánh dấu / tiến độ đọc cao nhất / mở gần nhất
            grp.sort(
                key=lambda x: (
                    len(x.get("bookmarks") or []),
                    1 if x.get("fav") else 0,
                    int(x.get("pos") or 0),
                    int(x.get("opened") or 0),
                    int(x.get("added") or 0),
                ),
                reverse=True,
            )
            keeper = grp[0]
            k_chars = max(1, int(keeper.get("chars") or 0))
            for other in grp[1:]:
                o_chars = int(other.get("chars") or 0)
                if abs(k_chars - o_chars) / k_chars <= 0.03:
                    dup_candidates += 1
                    if deduplicate:
                        # Gộp đánh dấu từ bản phụ sang bản chính trước khi xóa bản phụ
                        merged_bms = _clean_bookmarks([*(keeper.get("bookmarks") or []), *(other.get("bookmarks") or [])])
                        if merged_bms != keeper.get("bookmarks"):
                            keeper["bookmarks"] = merged_bms
                            keeper["updated"] = now_ms
                        if other.get("fav") and not keeper.get("fav"):
                            keeper["fav"] = True
                            keeper["updated"] = now_ms
                        to_remove.append(other["id"])

        if deduplicate and to_remove:
            for rid in to_remove:
                self.delete(rid)
                merged_dups += 1

        with self.lock:
            if repaired_cnt or catalog_cnt or merged_dups:
                self._write_library()
                self._root.urgent = True

        return {
            "total": len(self.library),
            "repaired_encoding": repaired_cnt,
            "recataloged": catalog_cnt,
            "duplicates_found": dup_candidates,
            "duplicates_merged": merged_dups,
            "docs": self.list(),
        }

    def get_pronounce(self) -> dict[str, str]:
        if self.parent is not None:
            return dict(self.settings.get("custom_abbr") or {})
        return speechnorm.get_custom_abbr()

    def set_pronounce(self, mapping: dict[str, str]) -> dict[str, str]:
        with self.lock:
            if self.parent is not None:
                cleaned = {str(k).strip()[:40]: str(v).strip()[:120] for k, v in (mapping or {}).items() if str(k).strip() and str(v).strip()}
            else:
                cleaned = speechnorm.set_custom_abbr(mapping)
            self.settings["custom_abbr"] = cleaned
            self._write_settings()
            self._root.urgent = True
            return cleaned

    def _write_settings(self) -> None:
        self.base_dir.mkdir(parents=True, exist_ok=True)
        tmp = self.settings_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.settings, ensure_ascii=False), "utf-8")
        tmp.replace(self.settings_path)
        self._queue_dirty("settings.json")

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

    # ------------------------------------------------------------------ tự động cập nhật văn bản Đảng · Quốc hội · Chính phủ
    def get_auto_policy(self) -> dict:
        with self.lock:
            raw = dict(DEFAULT_AUTO_POLICY)
            saved = self.settings.get("auto_policy")
            if isinstance(saved, dict):
                raw.update(saved)
            raw["enabled"] = bool(raw.get("enabled", True))
            srcs = [s for s in (raw.get("sources") or []) if s in ("party", "na", "gov")]
            raw["sources"] = srcs if "sources" in (saved or {}) else ["party", "na", "gov"]
            raw["scope"] = raw.get("scope") if raw.get("scope") in ("full", "official", "all") else "official"
            raw["interval_hours"] = max(1, min(72, int(raw.get("interval_hours") or 6)))
            raw["max_per_sync"] = max(1, min(10, int(raw.get("max_per_sync") or 3)))
            raw["auto_group_series"] = bool(raw.get("auto_group_series", True))
            raw["auto_doc_count"] = sum(1 for d in self.library.values() if d.get("auto_added"))
            return raw

    def update_auto_policy(self, patch: dict) -> dict:
        with self.lock:
            cur = self.get_auto_policy()
            cur.pop("auto_doc_count", None)
            if "enabled" in patch and patch["enabled"] is not None:
                cur["enabled"] = bool(patch["enabled"])
            if "sources" in patch and patch["sources"] is not None:
                cur["sources"] = [s for s in patch["sources"] if s in ("party", "na", "gov")]
            if "scope" in patch and patch["scope"] in ("full", "official", "all"):
                cur["scope"] = patch["scope"]
            if "interval_hours" in patch and patch["interval_hours"] is not None:
                cur["interval_hours"] = max(1, min(72, int(patch["interval_hours"])))
            if "max_per_sync" in patch and patch["max_per_sync"] is not None:
                cur["max_per_sync"] = max(1, min(10, int(patch["max_per_sync"])))
            if "auto_group_series" in patch and patch["auto_group_series"] is not None:
                cur["auto_group_series"] = bool(patch["auto_group_series"])
            self.settings["auto_policy"] = cur
            self._write_settings()
            self.urgent = True
            return self.get_auto_policy()

    def has_policy_doc(self, url: str, title: str, code: str = "") -> bool:
        """Kiểm tra văn bản này đã từng được nạp vào kho sách chưa (theo URL, số hiệu hoặc tên chuẩn)."""
        ft = re.sub(r"^toan van:?\s*", "", _fold_vi(title)).strip()
        code_up = (code or "").strip().upper()
        with self.lock:
            cfg = self.settings.get("auto_policy") or {}
            if url and url in (cfg.get("seen_urls") or []):
                return True
            if code_up and len(code_up) >= 5 and code_up in (cfg.get("dismissed_codes") or []):
                return True
            for d in self.library.values():
                if url and d.get("src_url") == url:
                    return True
                if code_up and len(code_up) >= 5 and (d.get("code") or "").upper() == code_up:
                    return True
                dt = re.sub(r"^toan van:?\s*", "", _fold_vi(d.get("title") or "")).strip()
                if ft and dt and (ft == dt or (len(ft) >= 28 and (ft[:48] == dt[:48]))):
                    return True
        return False

    def record_auto_policy_sync(self, added_titles: list[str], seen_new_urls: list[str]) -> dict:
        with self.lock:
            cur = self.get_auto_policy()
            cur.pop("auto_doc_count", None)
            cur["last_check"] = int(time.time() * 1000)
            cur["last_added_count"] = len(added_titles)
            if added_titles:
                cur["last_added_titles"] = (added_titles + list(cur.get("last_added_titles") or []))[:12]
            seen = list(cur.get("seen_urls") or [])
            for u in seen_new_urls:
                if u and u not in seen:
                    seen.append(u)
            cur["seen_urls"] = seen[-600:]
            self.settings["auto_policy"] = cur
            self._write_settings()
            if added_titles:
                self.urgent = True
            return self.get_auto_policy()

    def search_all(self, query: str, max_docs: int = 25, per_doc: int = 8) -> list[dict]:
        """Quét từ khoá (có dấu hoặc không dấu, bỏ qua dấu phẩy/ngoặc giữa câu) xuyên toàn bộ kho sách."""
        fq_raw = _fold_vi(query).strip()
        fq_clean = re.sub(r"[^a-z0-9]+", " ", fq_raw).strip()
        if len(fq_raw) < 2:
            return []
        docs = self.list()
        results: list[dict] = []
        for meta in docs:
            content = self.get_content(meta["id"])
            if not content:
                continue
            paras = content.get("paragraphs") or []
            chaps = content.get("chapters") or []
            para_chap: dict[int, str] = {}
            for c in chaps:
                para_chap[int(c.get("p") or 0)] = str(c.get("title") or "")
            cur_chap = "Đầu tài liệu"
            seg_idx = 0
            total_hits = 0
            matches: list[dict] = []
            for pi, p in enumerate(paras):
                if pi in para_chap:
                    cur_chap = para_chap[pi]
                for s in (p.get("s") or []):
                    fs = _fold_vi(s)
                    if fq_raw in fs or (len(fq_clean) >= 2 and fq_clean in re.sub(r"[^a-z0-9]+", " ", fs)):
                        total_hits += 1
                        if len(matches) < per_doc:
                            matches.append({"seg": seg_idx, "chapter": cur_chap[:90], "text": s[:240]})
                    seg_idx += 1
            if total_hits > 0:
                results.append({
                    "doc_id": meta["id"],
                    "title": meta.get("title") or "Tài liệu",
                    "cat": meta.get("cat") or "article",
                    "total_hits": total_hits,
                    "matches": matches,
                })
                if len(results) >= max_docs:
                    break
        results.sort(key=lambda r: r["total_hits"], reverse=True)
        return results

    def compare_docs(self, base_id: str, target_id: str) -> dict | None:
        """Đối chiếu văn bản mới (target) với văn bản gốc/cũ (base) để rút ra các đoạn/điều khoản mới hoặc sửa đổi."""
        m_base, m_targ = self.get_meta(base_id), self.get_meta(target_id)
        c_base, c_targ = self.get_content(base_id), self.get_content(target_id)
        if not m_base or not m_targ or not c_base or not c_targ:
            return None

        tok_re = re.compile(r"[a-z]{2,}|\d+(?:[.,]\d+)?")
        num_re = re.compile(r"\d+(?:[.,]\d+)?")

        def tok_pair(txt: str) -> tuple[set[str], set[str]]:
            folded = _fold_vi(txt)
            return set(tok_re.findall(folded)), set(num_re.findall(folded))

        base_sets = [
            tok_pair(" ".join(p.get("s") or []))
            for p in (c_base.get("paragraphs") or [])
            if p.get("k") != "fn"
        ]
        base_sets = [(bs, bn) for bs, bn in base_sets if len(bs) >= 4]

        para_chap = {int(c.get("p") or 0): str(c.get("title") or "") for c in (c_targ.get("chapters") or [])}
        cur_chap = "Đầu văn bản"
        seg_idx = 0
        same_cnt = 0
        new_items: list[dict] = []
        for pi, p in enumerate(c_targ.get("paragraphs") or []):
            if pi in para_chap:
                cur_chap = para_chap[pi]
            segs = p.get("s") or []
            p_start = seg_idx
            seg_idx += len(segs)
            if p.get("k") in ("fn", "h"):
                continue
            full_txt = " ".join(segs).strip()
            if len(full_txt) < 35:
                continue
            ts, tn = tok_pair(full_txt)
            if len(ts) < 5:
                continue
            best_overlap = 0.0
            for bs, bn in base_sets:
                inter = len(ts & bs)
                if inter:
                    ov = inter / max(1, len(ts | bs))
                    if (tn or bn) and tn != bn and ov > 0.45:
                        ov = 0.45
                    if ov > best_overlap:
                        best_overlap = ov
                        if best_overlap >= 0.72:
                            break
            if best_overlap >= 0.68:
                same_cnt += 1
            else:
                new_items.append({
                    "seg": p_start,
                    "chapter": cur_chap[:100],
                    "text": full_txt[:300],
                    "kind": "amended" if best_overlap >= 0.25 else "new",
                    "novelty": round((1.0 - best_overlap) * 100),
                })

        spoken = [f"Đối chiếu điểm mới của {m_targ.get('title')} so với {m_base.get('title')}. Phát hiện {len(new_items)} đoạn có nội dung mới hoặc sửa đổi."]
        for idx, it in enumerate(new_items[:10], 1):
            spoken.append(f"Điểm mới {idx}, tại {it['chapter']}: {it['text']}")

        return {
            "base_title": m_base.get("title"),
            "target_title": m_targ.get("title"),
            "target_id": target_id,
            "same_count": same_cnt,
            "new_count": len(new_items),
            "new_items": new_items[:60],
            "spoken_text": " ".join(spoken),
        }

    def _remember_dismissed_policy(self, meta: dict) -> bool:
        """Ghi nhớ văn bản tự động cập nhật đã bị người dùng xoá để tiến trình ngầm không bao giờ tải lại."""
        url = str(meta.get("src_url") or "").strip()
        code = str(meta.get("code") or "").strip().upper()
        if not (meta.get("auto_added") or url):
            return False
        cur = dict(self.settings.get("auto_policy") or DEFAULT_AUTO_POLICY)
        changed = False
        if url:
            seen = list(cur.get("seen_urls") or [])
            if url not in seen:
                seen.append(url)
                cur["seen_urls"] = seen[-600:]
                changed = True
        if code and len(code) >= 5:
            dis = list(cur.get("dismissed_codes") or [])
            if code not in dis:
                dis.append(code)
                cur["dismissed_codes"] = dis[-400:]
                changed = True
        if changed:
            self.settings["auto_policy"] = cur
        return changed

    def delete(self, doc_id: str) -> bool:
        with self.lock:
            meta = self.library.pop(doc_id, None)
            if meta is None:
                return False
            p = self.docs_dir / f"{_safe(doc_id)}.json"
            try:
                p.unlink()
            except OSError:
                pass
            if self._remember_dismissed_policy(meta):
                self._write_settings()
            self._write_library()
            self._queue_deleted(f"docs/{p.name}")
            return True

    def batch_delete(self, doc_ids: list[str]) -> int:
        """Xoá hàng loạt nhiều tài liệu chỉ trong 1 lần ghi ổ đĩa và 1 lần đồng bộ kho từ xa."""
        if not doc_ids:
            return 0
        removed = 0
        settings_dirty = False
        with self.lock:
            for doc_id in doc_ids[:500]:
                meta = self.library.pop(doc_id, None)
                if meta is None:
                    continue
                removed += 1
                if self._remember_dismissed_policy(meta):
                    settings_dirty = True
                p = self.docs_dir / f"{_safe(doc_id)}.json"
                try:
                    p.unlink()
                except OSError:
                    pass
                self._queue_deleted(f"docs/{p.name}")
            if removed:
                if settings_dirty:
                    self._write_settings()
                self._write_library()
        return removed

    def batch_move(self, doc_ids: list[str], cat: str | None = None, series: str | None = None) -> int:
        """Chuyển hàng loạt nhiều tài liệu sang một Kho thông minh (hoặc Bộ sách/Hồ sơ) cùng lúc."""
        if not doc_ids:
            return 0
        valid_cats = {"party", "theory", "law", "defense", "study", "book", "article"}
        now_ms = int(time.time() * 1000)
        moved = 0
        with self.lock:
            for doc_id in doc_ids[:500]:
                meta = self.library.get(doc_id)
                if not meta:
                    continue
                if cat and cat in valid_cats:
                    meta["cat"] = cat
                    meta["cat_manual"] = True
                    meta["dtype"] = catalog.detect_doc_type(
                        str(meta.get("title") or ""), cat, str(meta.get("code") or ""), str(meta.get("ext") or ""), int(meta.get("chars") or 0)
                    )
                if series is not None:
                    meta["series"] = series.strip()[:120]
                    meta["series_manual"] = True
                    if not meta["series"]:
                        meta["vol"] = 0
                meta["updated"] = now_ms
                moved += 1
            if moved:
                self._write_library()
                self._root.urgent = True
        return moved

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
                for f in sorted(add, key=lambda x: x.endswith("library.json")):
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
