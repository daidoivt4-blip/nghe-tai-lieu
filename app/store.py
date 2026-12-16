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
import threading
import time
from pathlib import Path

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

META_FIELDS = ("id", "title", "ext", "added", "chars", "segCount", "pos", "finished", "updated", "opened")


class Store:
    def __init__(self) -> None:
        self.lock = threading.RLock()
        self.docs_dir = DATA_DIR / "docs"
        self.lib_path = DATA_DIR / "library.json"
        self.library: dict[str, dict] = {}
        self.dirty_files: set[str] = set()     # đường dẫn tương đối cần đẩy lên HF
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
                self.library = {d["id"]: d for d in data.get("docs", []) if "id" in d}
            except Exception as e:  # noqa: BLE001
                log.error("library.json lỗi: %s", e)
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
            for k in ("pos", "finished", "opened", "title"):
                if k in fields and fields[k] is not None:
                    meta[k] = fields[k]
            meta["updated"] = upd
            self._write_library()
            return meta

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
