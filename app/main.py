"""Web nghe tài liệu: FastAPI backend."""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import os
import re
import tempfile
import time
import uuid
from pathlib import Path

from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import catalog, tts
from .extract import ExtractError, _tesseract_available, extract, extract_images, extract_url
from .policy import ISSUER_LABELS, ISSUER_SERIES, fetch_autosync_candidates, fetch_policies
from .store import Store, auto_category, store
from .summarize import summarize_segments
from .textproc import build_document

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("app")

VERSION = "1.0.0"
ROOT = Path(__file__).resolve().parent.parent
STATIC = ROOT / "static"
APP_PASSWORD = os.environ.get("APP_PASSWORD", "").strip()
MAX_UPLOAD_MB = int(os.environ.get("MAX_UPLOAD_MB", "100"))
WORK_DIR = Path(tempfile.gettempdir()) / "docnghe"
WORK_DIR.mkdir(parents=True, exist_ok=True)

app = FastAPI(title="Nghe Tài Liệu", version=VERSION, docs_url=None, redoc_url=None)


@app.on_event("startup")
async def _startup() -> None:
    await asyncio.to_thread(store.init)
    asyncio.create_task(store.sync_loop())
    asyncio.create_task(_auto_policy_daemon())


@app.on_event("shutdown")
async def _shutdown() -> None:
    await asyncio.to_thread(store.flush)
    if tts._cluster._sess and not tts._cluster._sess.closed:
        await tts._cluster._sess.close()


def _new_meta(doc: dict, filename: str) -> dict:
    ext = (os.path.splitext(filename)[1].lstrip(".") or "text").lower()[:5]
    now = int(time.time() * 1000)
    return {
        "id": uuid.uuid4().hex, "title": doc["title"], "ext": ext, "added": now, "opened": 0,
        "chars": doc["chars"], "segCount": sum(len(p["s"]) for p in doc["paragraphs"]),
        "pos": 0, "finished": False, "updated": now,
        "cat": auto_category(doc["title"], ext, doc["chars"]), "fav": False, "bookmarks": [],
    }


def _save_doc(doc: dict, filename: str, target_store: Store | None = store) -> dict:
    meta = _new_meta(doc, filename)
    content = {"paragraphs": doc["paragraphs"], "chapters": doc["chapters"]}
    if target_store is None:
        # Chế độ khách dùng riêng công cụ: biên mục chuẩn xác nhưng KHÔNG ghi bất kỳ dữ liệu nào lên máy chủ của chủ sở hữu
        enriched = catalog.catalog_document(meta, content, auto_retitle=True)
        doc["title"] = enriched["title"]
        return enriched
    saved = target_store.add(meta, content)
    doc["title"] = saved["title"]
    return saved


# ----------------------------------------------------------------------------- auth (chủ sở hữu + khách dùng riêng + tài khoản độc lập)
def _secret_bytes() -> bytes:
    return (APP_PASSWORD or "nghe-tai-lieu-open-secret").encode()


def _token_for(pw: str) -> str:
    return hmac.new(pw.encode(), b"nghe-tai-lieu-v1", hashlib.sha256).hexdigest()


def _guest_token() -> str:
    sig = hmac.new(_secret_bytes(), b"guest-tool-v1", hashlib.sha256).hexdigest()[:28]
    return f"guest.{sig}"


def _space_token(rec: dict) -> str:
    uid = rec["uid"]
    pw_part = rec["hash"][:16]
    sig = hmac.new(_secret_bytes(), f"space-v1:{uid}:{pw_part}".encode(), hashlib.sha256).hexdigest()[:28]
    return f"sp.{uid}.{sig}"


def _resolve_token(x_token: str | None) -> dict | None:
    if not x_token:
        if not APP_PASSWORD:
            return {"uid": "owner", "role": "owner", "name": "Chủ sở hữu"}
        return None
    tok = x_token.strip()
    if APP_PASSWORD and hmac.compare_digest(tok, _token_for(APP_PASSWORD)):
        return {"uid": "owner", "role": "owner", "name": "Chủ sở hữu"}
    if not APP_PASSWORD and tok == "":
        return {"uid": "owner", "role": "owner", "name": "Chủ sở hữu"}
    if hmac.compare_digest(tok, _guest_token()):
        return {"uid": "guest", "role": "guest", "name": "Kho riêng trên thiết bị này"}
    if tok.startswith("sp."):
        parts = tok.split(".")
        if len(parts) == 3:
            rec = store.space_by_uid(parts[1])
            if rec and hmac.compare_digest(tok, _space_token(rec)):
                return {"uid": rec["uid"], "role": "user", "name": rec["name"]}
    return None


def require_auth(x_token: str | None = Header(default=None)) -> dict:
    actor = _resolve_token(x_token)
    if actor is None:
        raise HTTPException(status_code=401, detail="Cần đăng nhập")
    return actor


def _store_for(actor: dict) -> Store | None:
    role = actor.get("role")
    if role == "owner":
        return store
    if role == "user":
        return store.get_space(actor["uid"])
    return None  # guest: lưu 100% cục bộ trên trình duyệt của người dùng đó


class LoginIn(BaseModel):
    password: str
    username: str = ""


class SpaceAuthIn(BaseModel):
    username: str = Field(..., min_length=2, max_length=40)
    password: str = Field(..., min_length=4, max_length=120)


@app.post("/api/login")
async def login(body: LoginIn):
    uname = (body.username or "").strip()
    pw = body.password.strip()
    if uname:
        rec = await asyncio.to_thread(store.authenticate_space, uname, pw)
        if rec:
            return {"token": _space_token(rec), "uid": rec["uid"], "role": "user", "name": rec["name"]}
        await asyncio.sleep(1.0)
        raise HTTPException(status_code=401, detail="Sai tên tài khoản hoặc mật khẩu")
    if not APP_PASSWORD:
        return {"token": "", "uid": "owner", "role": "owner", "name": "Chủ sở hữu"}
    if hmac.compare_digest(pw, APP_PASSWORD):
        return {"token": _token_for(APP_PASSWORD), "uid": "owner", "role": "owner", "name": "Chủ sở hữu"}
    await asyncio.sleep(1.2)  # chống dò mật khẩu
    raise HTTPException(status_code=401, detail="Sai mật khẩu")


@app.post("/api/guest")
async def guest_session():
    """Cấp phiên dùng công cụ độc lập cho người khác (lưu 100% trên thiết bị của họ, tách biệt hoàn toàn với chủ sở hữu)."""
    return {"token": _guest_token(), "uid": "guest", "role": "guest", "name": "Kho riêng trên thiết bị"}


@app.post("/api/space/register")
async def space_register(body: SpaceAuthIn):
    try:
        rec = await asyncio.to_thread(store.register_space, body.username, body.password)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return {"token": _space_token(rec), "uid": rec["uid"], "role": "user", "name": rec["name"]}


@app.post("/api/space/login")
async def space_login(body: SpaceAuthIn):
    rec = await asyncio.to_thread(store.authenticate_space, body.username, body.password)
    if not rec:
        await asyncio.sleep(1.0)
        raise HTTPException(status_code=401, detail="Sai tên tài khoản hoặc mật khẩu")
    return {"token": _space_token(rec), "uid": rec["uid"], "role": "user", "name": rec["name"]}


@app.get("/api/config")
async def config():
    return {
        "version": VERSION,
        "password_required": bool(APP_PASSWORD),
        "guest_enabled": True,
        "spaces_enabled": True,
        "voices": tts.available_voices(),
        "default_voice": tts.default_voice(),
        "ocr": _tesseract_available(),
        "max_upload_mb": MAX_UPLOAD_MB,
        "sync": True,
        "persistent": store.persistent,
    }


@app.get("/api/me")
async def me(actor: dict = Depends(require_auth)):
    return {"ok": True, "uid": actor["uid"], "role": actor["role"], "name": actor["name"]}


@app.get("/api/health")
async def health():
    return {"ok": True, "tts": tts.stats(), "vieneu": tts.vieneu_status(), "jobs": len(JOBS)}


@app.get("/api/manifest.webmanifest")
async def dynamic_manifest(mode: str = ""):
    """Khi người nhận link /congcu bấm 'Thêm vào MH chính' trên iPhone/Android, biểu tượng màn hình chính sẽ mở thẳng vào /congcu độc lập."""
    is_cc = mode in ("guest", "congcu")
    data = {
        "name": "Nghe Tài Liệu",
        "short_name": "Nghe TL",
        "description": "Tải lên Word, PDF, sách EPUB và nghe AI đọc giọng tiếng Việt tự nhiên.",
        "start_url": "/congcu" if is_cc else "/",
        "scope": "/",
        "display": "standalone",
        "orientation": "portrait",
        "background_color": "#0f1117",
        "theme_color": "#4f46e5",
        "lang": "vi",
        "icons": [
            {"src": "/icons/icon-192.png", "sizes": "192x192", "type": "image/png", "purpose": "any"},
            {"src": "/icons/icon-512.png", "sizes": "512x512", "type": "image/png", "purpose": "any"},
            {"src": "/icons/maskable-512.png", "sizes": "512x512", "type": "image/png", "purpose": "maskable"},
        ],
    }
    return JSONResponse(data, media_type="application/manifest+json")


@app.on_event("startup")
async def _warm_vieneu() -> None:
    # kết nối sẵn cụm GPU/CPU VieNeu v3 Turbo (tức thì, 0 MB RAM); chỉ nạp sẵn mô hình nội bộ trên máy nhiều RAM
    async def warm():
        if tts.USE_REMOTE_CLUSTER:
            try:
                await tts._cluster.warm()
            except Exception as e:  # noqa: BLE001
                log.warning("Không kết nối được cụm VieNeu: %s", e)
        if tts.VIENEU_ENABLED and (os.environ.get("VIENEU_WARMUP") == "force" or (not tts.USE_REMOTE_CLUSTER and os.environ.get("VIENEU_WARMUP", "1") == "1")):
            try:
                await asyncio.to_thread(tts._vieneu_sync, "Xin chào.", tts.VIENEU_PRESETS[0][0])
            except Exception as e:  # noqa: BLE001
                log.warning("Không nạp được VieNeu nội bộ: %s", e)

    asyncio.create_task(warm())


# ----------------------------------------------------------------------------- jobs
JOBS: dict[str, dict] = {}
JOB_TTL = 3 * 3600


def _new_job(kind: str, uid: str = "owner") -> dict:
    _cleanup_jobs()
    jid = uuid.uuid4().hex
    job = {"id": jid, "kind": kind, "uid": uid, "status": "running", "progress": 0.0, "message": "Đang xử lý...",
           "created": time.time(), "result": None, "error": None, "file": None}
    JOBS[jid] = job
    return job


def _cleanup_jobs() -> None:
    now = time.time()
    for jid in [k for k, j in JOBS.items() if now - j["created"] > JOB_TTL]:
        f = JOBS[jid].get("file")
        if f:
            try:
                os.remove(f)
            except OSError:
                pass
        JOBS.pop(jid, None)


def _public(job: dict) -> dict:
    return {k: job[k] for k in ("id", "kind", "status", "progress", "message", "result", "error")}


@app.get("/api/jobs/{jid}")
async def job_status(jid: str, actor: dict = Depends(require_auth)):
    job = JOBS.get(jid)
    if not job or job.get("uid") != actor["uid"]:
        raise HTTPException(404, "Không tìm thấy tác vụ (máy chủ có thể vừa khởi động lại)")
    return _public(job)


# ----------------------------------------------------------------------------- extract
@app.post("/api/extract")
async def extract_file(file: UploadFile = File(...), actor: dict = Depends(require_auth)):
    data = await file.read()
    if not data:
        raise HTTPException(400, "File rỗng")
    if len(data) > MAX_UPLOAD_MB * 1024 * 1024:
        raise HTTPException(413, f"File quá lớn (tối đa {MAX_UPLOAD_MB} MB)")
    name = file.filename or "tai-lieu"
    job = _new_job("extract", uid=actor["uid"])
    target_st = _store_for(actor)
    title = re.sub(r"\.[A-Za-z0-9]{2,5}$", "", os.path.basename(name)).replace("_", " ").strip() or "Tài liệu"

    def progress(p: float, msg: str) -> None:
        job["progress"] = round(min(0.99, max(0.0, p)), 3)
        job["message"] = msg

    async def run():
        try:
            if len(data) > 2 * 1024 * 1024:
                await asyncio.to_thread(tts.release_memory)
            blocks = await asyncio.to_thread(extract, name, data, progress)
            progress(0.99, "Đang chia câu và lưu vào thư viện...")
            doc = await asyncio.to_thread(build_document, blocks, title)
            if not doc["paragraphs"]:
                raise ExtractError("Không tìm thấy nội dung chữ nào để đọc.")
            meta = await asyncio.to_thread(_save_doc, doc, name, target_st)
            job["result"] = {"meta": meta, "doc": doc}
            job["status"] = "done"
            job["progress"] = 1.0
            job["message"] = "Xong"
        except ExtractError as e:
            job["status"], job["error"] = "error", str(e)
        except Exception as e:  # noqa: BLE001
            log.exception("extract failed")
            job["status"], job["error"] = "error", f"Lỗi xử lý file: {e}"

    asyncio.create_task(run())
    return {"job_id": job["id"]}


@app.post("/api/extract-images")
async def extract_multi_images(files: list[UploadFile] = File(...), title: str = Form(default=""), actor: dict = Depends(require_auth)):
    """Nhận nhiều ảnh chụp trang sách từ camera điện thoại và ghép thành 1 cuốn tài liệu duy nhất."""
    if not files:
        raise HTTPException(400, "Chưa có ảnh trang sách nào")
    if len(files) > 50:
        raise HTTPException(400, "Mỗi lần quét tối đa 50 trang ảnh")
    raw_pages: list[bytes] = []
    total_bytes = 0
    for f in files:
        b = await f.read()
        if b:
            total_bytes += len(b)
            if total_bytes > MAX_UPLOAD_MB * 1024 * 1024:
                raise HTTPException(413, f"Tổng dung lượng ảnh quá lớn (tối đa {MAX_UPLOAD_MB} MB)")
            raw_pages.append(b)
    if not raw_pages:
        raise HTTPException(400, "Ảnh rỗng")
    doc_title = title.strip()[:200] or f"Sách chụp ({len(raw_pages)} trang)"
    job = _new_job("extract", uid=actor["uid"])
    target_st = _store_for(actor)

    def progress(p: float, msg: str) -> None:
        job["progress"] = round(min(0.99, max(0.0, p)), 3)
        job["message"] = msg

    async def run():
        try:
            blocks = await asyncio.to_thread(extract_images, raw_pages, progress)
            progress(0.99, "Đang ghép các trang và lưu vào thư viện...")
            doc = await asyncio.to_thread(build_document, blocks, doc_title)
            if not doc["paragraphs"]:
                raise ExtractError("Không nhận ra chữ nào trong các trang đã chụp.")
            meta = await asyncio.to_thread(_save_doc, doc, "sach-chup.jpg", target_st)
            job["result"] = {"meta": meta, "doc": doc}
            job["status"], job["progress"], job["message"] = "done", 1.0, "Xong"
        except ExtractError as e:
            job["status"], job["error"] = "error", str(e)
        except Exception as e:  # noqa: BLE001
            log.exception("extract-images failed")
            job["status"], job["error"] = "error", f"Lỗi quét trang sách: {e}"

    asyncio.create_task(run())
    return {"job_id": job["id"]}


class UrlIn(BaseModel):
    url: str = Field(..., max_length=2000)


@app.post("/api/extract-url")
async def extract_from_url(body: UrlIn, actor: dict = Depends(require_auth)):
    job = _new_job("extract", uid=actor["uid"])
    target_st = _store_for(actor)

    def progress(p: float, msg: str) -> None:
        job["progress"] = round(min(0.99, max(0.0, p)), 3)
        job["message"] = msg

    async def run():
        try:
            title, blocks = await asyncio.to_thread(extract_url, body.url, progress)
            doc = await asyncio.to_thread(build_document, blocks, title or "Bài viết từ web")
            if not doc["paragraphs"]:
                raise ExtractError("Không tìm thấy nội dung chữ trên trang này.")
            meta = await asyncio.to_thread(_save_doc, doc, "trang-web.web", target_st)
            job["result"] = {"meta": meta, "doc": doc}
            job["status"], job["progress"], job["message"] = "done", 1.0, "Xong"
        except ExtractError as e:
            job["status"], job["error"] = "error", str(e)
        except Exception as e:  # noqa: BLE001
            log.exception("extract-url failed")
            job["status"], job["error"] = "error", f"Lỗi lấy bài từ link: {e}"

    asyncio.create_task(run())
    return {"job_id": job["id"]}


class TextIn(BaseModel):
    title: str = "Văn bản dán"
    text: str = Field(..., max_length=3_000_000)


@app.post("/api/extract-text")
async def extract_text(body: TextIn, actor: dict = Depends(require_auth)):
    from .extract import text_to_blocks

    doc = build_document(text_to_blocks(body.text), body.title.strip() or "Văn bản dán")
    if not doc["paragraphs"]:
        raise HTTPException(400, "Không có nội dung để đọc")
    meta = _save_doc(doc, "van-ban.text", _store_for(actor))
    return {"meta": meta, "doc": doc}


# ----------------------------------------------------------------------------- thư viện đồng bộ (tách biệt theo từng tài khoản)
@app.get("/api/library")
async def library_list(actor: dict = Depends(require_auth)):
    st = _store_for(actor)
    if st is None:
        return {"docs": [], "persistent": False, "mode": "guest"}
    return {"docs": st.list(), "persistent": st.persistent, "mode": actor["role"]}


@app.get("/api/library/{doc_id}")
async def library_get(doc_id: str, actor: dict = Depends(require_auth)):
    st = _store_for(actor)
    if st is None:
        raise HTTPException(404, "Tài liệu lưu riêng trên thiết bị này")
    content = await asyncio.to_thread(st.get_content, doc_id)
    meta = st.get_meta(doc_id)
    if content is None or meta is None:
        raise HTTPException(404, "Tài liệu không còn trên máy chủ")
    return {"meta": meta, "content": content}


class ProgressIn(BaseModel):
    pos: int | None = None
    finished: bool | None = None
    opened: int | None = None
    title: str | None = Field(default=None, max_length=300)
    cat: str | None = Field(default=None, max_length=24)
    cat_manual: bool | None = None
    fav: bool | None = None
    series: str | None = Field(default=None, max_length=120)
    series_manual: bool | None = None
    vol: int | None = Field(default=None, ge=0, le=999)
    code: str | None = Field(default=None, max_length=40)
    sub: str | None = Field(default=None, max_length=180)
    dtype: str | None = Field(default=None, max_length=80)
    bookmarks: list[dict] | None = None
    updated: int | None = None


@app.put("/api/library/{doc_id}")
async def library_update(doc_id: str, body: ProgressIn, actor: dict = Depends(require_auth)):
    st = _store_for(actor)
    if st is None:
        return {"ok": True}
    meta = st.update(doc_id, body.model_dump())
    if meta is None:
        raise HTTPException(404, "Tài liệu không còn trên máy chủ")
    return meta


@app.delete("/api/library/{doc_id}")
async def library_delete(doc_id: str, actor: dict = Depends(require_auth)):
    st = _store_for(actor)
    if st is not None:
        st.delete(doc_id)
    return {"ok": True}


class BatchDeleteIn(BaseModel):
    ids: list[str] = Field(default_factory=list, max_length=500)


@app.post("/api/library/batch-delete")
async def library_batch_delete(body: BatchDeleteIn, actor: dict = Depends(require_auth)):
    st = _store_for(actor)
    if st is None:
        return {"ok": True, "removed": len(body.ids)}
    removed = await asyncio.to_thread(st.batch_delete, body.ids)
    return {"ok": True, "removed": removed}


class BatchMoveIn(BaseModel):
    ids: list[str] = Field(default_factory=list, max_length=500)
    cat: str | None = Field(default=None, max_length=24)
    series: str | None = Field(default=None, max_length=120)


@app.post("/api/library/batch-move")
async def library_batch_move(body: BatchMoveIn, actor: dict = Depends(require_auth)):
    st = _store_for(actor)
    if st is None:
        return {"ok": True, "moved": len(body.ids)}
    moved = await asyncio.to_thread(st.batch_move, body.ids, body.cat, body.series)
    return {"ok": True, "moved": moved}


class ImportIn(BaseModel):
    meta: dict
    content: dict


@app.post("/api/library/import")
async def library_import(body: ImportIn, actor: dict = Depends(require_auth)):
    """Đưa tài liệu đang có sẵn trên thiết bị lên không gian lưu trữ của chính tài khoản đó."""
    st = _store_for(actor)
    m = body.meta
    if st is None:
        return m
    if not m.get("id") or not isinstance(body.content.get("paragraphs"), list):
        raise HTTPException(400, "Dữ liệu không hợp lệ")
    if st.get_meta(m["id"]):
        return st.get_meta(m["id"])
    content = {"paragraphs": body.content["paragraphs"], "chapters": body.content.get("chapters", [])}
    return await asyncio.to_thread(st.add, m, content)


class OrganizeIn(BaseModel):
    deduplicate: bool = False


@app.post("/api/library/organize")
async def library_organize(body: OrganizeIn, actor: dict = Depends(require_auth)):
    """Chuẩn hóa kho sách khoa học của tài khoản hiện tại."""
    st = _store_for(actor)
    if st is None:
        return {"total": 0, "repaired_encoding": 0, "recataloged": 0, "duplicates_found": 0, "duplicates_merged": 0, "docs": []}
    return await asyncio.to_thread(st.organize_library, body.deduplicate)


class PronounceIn(BaseModel):
    items: dict[str, str] = Field(default_factory=dict)


@app.get("/api/pronounce")
async def pronounce_get(actor: dict = Depends(require_auth)):
    st = _store_for(actor)
    return {"items": st.get_pronounce() if st is not None else {}}


@app.put("/api/pronounce")
async def pronounce_put(body: PronounceIn, actor: dict = Depends(require_auth)):
    if len(body.items) > 500:
        raise HTTPException(400, "Tối đa 500 mục từ điển riêng")
    st = _store_for(actor)
    if st is None:
        return {"items": body.items}
    cleaned = await asyncio.to_thread(st.set_pronounce, body.items)
    if actor["role"] == "owner":
        tts.clear_cache()
    return {"items": cleaned}


class StatsIn(BaseModel):
    day: str | None = Field(default=None, max_length=12)
    add_sec: int = Field(default=0, ge=0, le=600)
    goal_min: int | None = Field(default=None, ge=5, le=480)


@app.get("/api/stats")
async def stats_get(actor: dict = Depends(require_auth)):
    st = _store_for(actor)
    if st is None:
        return {"goal_min": 30, "days": {}}
    return st.get_stats()


@app.post("/api/stats")
async def stats_post(body: StatsIn, actor: dict = Depends(require_auth)):
    st = _store_for(actor)
    if st is None:
        return {"goal_min": body.goal_min or 30, "days": {}}
    return await asyncio.to_thread(st.update_stats, body.day, body.add_sec, body.goal_min)


class SummarizeIn(BaseModel):
    title: str = Field(default="Tài liệu", max_length=300)
    segments: list[str] = Field(..., max_length=15000)
    headings: list[str] = Field(default_factory=list, max_length=500)
    max_points: int = Field(default=6, ge=3, le=10)


@app.post("/api/summarize", dependencies=[Depends(require_auth)])
async def summarize_api(body: SummarizeIn):
    if not body.segments:
        raise HTTPException(400, "Không có nội dung để tóm tắt")
    return await asyncio.to_thread(
        summarize_segments, body.segments, body.headings, body.title.strip() or "Tài liệu", body.max_points
    )


# ----------------------------------------------------------------------------- chính sách mới, tìm kiếm chéo, so sánh, xuất Word, chia sẻ chỉ-nghe
@app.get("/api/policies", dependencies=[Depends(require_auth)])
async def policies_api(kind: str = "new", q: str = ""):
    items = await asyncio.to_thread(fetch_policies, kind, q[:150])
    return {"items": items}


# ----------------------------------------------------------------------------- tự động cập nhật văn bản Đảng · Quốc hội · Chính phủ
_AUTO_POLICY_LOCK = asyncio.Lock()
_AUTO_POLICY_RUNNING = False


def _sync_policies_blocking(max_override: int | None = None) -> dict:
    cfg = store.get_auto_policy()
    sources = cfg.get("sources") or []
    if not sources:
        return {"ok": True, "checked": 0, "added": [], "config": cfg}
    limit = max(1, min(10, int(max_override or cfg.get("max_per_sync") or 3)))
    candidates = fetch_autosync_candidates(sources, scope=cfg.get("scope", "official"))
    added_metas: list[dict] = []
    seen_urls: list[str] = []

    for cand in candidates:
        if len(added_metas) >= limit:
            break
        url = cand["url"]
        title = cand["title"]
        code = cand.get("code") or ""
        if store.has_policy_doc(url, title, code):
            continue
        seen_urls.append(url)
        try:
            ext_title, blocks = extract_url(url)
            doc = build_document(blocks, title or ext_title or "Văn bản mới")
            if not doc["paragraphs"] or int(doc.get("chars") or 0) < 900:
                continue
            meta = _new_meta(doc, "van-ban.web")
            issuer = cand.get("issuer") or "gov"
            meta["auto_added"] = True
            meta["issuer"] = issuer
            meta["src_url"] = url
            if code:
                meta["code"] = code
            if cfg.get("auto_group_series", True):
                meta["series"] = ISSUER_SERIES.get(issuer, "Văn bản pháp luật mới")
            date_part = f" ({cand['date']})" if cand.get("date") else ""
            code_part = f" · Số hiệu: {code}" if code else ""
            meta["sub"] = f"🆕 Tự động cập nhật{date_part} · {ISSUER_LABELS.get(issuer, 'Văn bản mới')}{code_part}"[:180]
            saved = store.add(meta, {"paragraphs": doc["paragraphs"], "chapters": doc["chapters"]})
            added_metas.append(saved)
            log.info("Tự động cập nhật văn bản [%s]: %s", issuer, saved.get("title"))
        except Exception as e:  # noqa: BLE001
            log.warning("Bỏ qua văn bản tự động %s: %s", url, e)

    updated_cfg = store.record_auto_policy_sync([m["title"] for m in added_metas], seen_urls)
    return {"ok": True, "checked": len(candidates), "added": added_metas, "config": updated_cfg}


async def run_auto_policy_sync(max_override: int | None = None) -> dict:
    global _AUTO_POLICY_RUNNING
    async with _AUTO_POLICY_LOCK:
        _AUTO_POLICY_RUNNING = True
        try:
            return await asyncio.to_thread(_sync_policies_blocking, max_override)
        finally:
            _AUTO_POLICY_RUNNING = False


async def _auto_policy_daemon() -> None:
    """Tiến trình ngầm tự động kiểm tra và nạp văn bản mới của Đảng, Quốc hội, Chính phủ theo chu kỳ."""
    await asyncio.sleep(16)
    while True:
        try:
            cfg = store.get_auto_policy()
            if cfg.get("enabled") and cfg.get("sources"):
                interval_ms = int(cfg.get("interval_hours") or 6) * 3600 * 1000
                last_check = int(cfg.get("last_check") or 0)
                if int(time.time() * 1000) - last_check >= interval_ms:
                    await run_auto_policy_sync()
        except Exception as e:  # noqa: BLE001
            log.warning("Tiến trình tự động cập nhật văn bản lỗi: %s", e)
        await asyncio.sleep(900)  # kiểm tra lịch mỗi 15 phút


class AutoPolicyPatchIn(BaseModel):
    enabled: bool | None = None
    sources: list[str] | None = None
    scope: str | None = None
    interval_hours: int | None = Field(default=None, ge=1, le=72)
    max_per_sync: int | None = Field(default=None, ge=1, le=10)
    auto_group_series: bool | None = None


class AutoPolicySyncIn(BaseModel):
    max_items: int | None = Field(default=None, ge=1, le=10)


@app.get("/api/auto-policy")
async def get_auto_policy_api(actor: dict = Depends(require_auth)):
    st = _store_for(actor)
    if st is None or actor["role"] != "owner":
        return {"enabled": False, "guest_or_space": True, "sources": ["party", "na", "gov"], "scope": "official", "interval_hours": 6, "auto_doc_count": 0, "running": False}
    cfg = st.get_auto_policy()
    cfg["running"] = _AUTO_POLICY_RUNNING
    return cfg


@app.put("/api/auto-policy")
async def put_auto_policy_api(body: AutoPolicyPatchIn, actor: dict = Depends(require_auth)):
    if actor["role"] != "owner":
        raise HTTPException(403, "Chế độ tự động cập nhật nền chỉ dành cho chủ sở hữu máy chủ; bạn có thể tải trực tiếp văn bản bên dưới.")
    cfg = await asyncio.to_thread(store.update_auto_policy, body.model_dump(exclude_none=True))
    cfg["running"] = _AUTO_POLICY_RUNNING
    return cfg


@app.post("/api/auto-policy/sync")
async def trigger_auto_policy_sync(body: AutoPolicySyncIn | None = None, actor: dict = Depends(require_auth)):
    if actor["role"] != "owner":
        raise HTTPException(403, "Hãy bấm trực tiếp nút 'Tải về kho sách & Nghe ngay' ở văn bản bạn muốn nghe bên dưới.")
    return await run_auto_policy_sync(body.max_items if body else None)


class LibSearchIn(BaseModel):
    q: str = Field(..., min_length=2, max_length=150)


@app.post("/api/library/search")
async def library_search_api(body: LibSearchIn, actor: dict = Depends(require_auth)):
    st = _store_for(actor)
    if st is None:
        return {"results": []}
    hits = await asyncio.to_thread(st.search_all, body.q)
    return {"results": hits}


class CompareIn(BaseModel):
    base_id: str
    target_id: str


@app.post("/api/library/compare")
async def library_compare_api(body: CompareIn, actor: dict = Depends(require_auth)):
    if body.base_id == body.target_id:
        raise HTTPException(400, "Hãy chọn 2 tài liệu khác nhau để so sánh")
    st = _store_for(actor)
    if st is None:
        raise HTTPException(400, "Chế độ lưu riêng trên thiết bị không lưu văn bản trên máy chủ")
    res = await asyncio.to_thread(st.compare_docs, body.base_id, body.target_id)
    if res is None:
        raise HTTPException(404, "Không tìm thấy nội dung 1 trong 2 tài liệu trên máy chủ")
    return res


class DocxExportIn(BaseModel):
    title: str = Field(default="Sổ tay đề cương", max_length=250)
    points: list[str] = Field(default_factory=list, max_length=100)
    metrics: list[str] = Field(default_factory=list, max_length=100)
    bookmarks: list[dict] = Field(default_factory=list, max_length=500)


def _build_docx_bytes(body: DocxExportIn) -> bytes:
    import io as _io
    import docx

    d = docx.Document()
    d.add_heading(body.title, level=0)
    color_names = {
        "yellow": "Luận điểm trọng tâm",
        "blue": "Số liệu & Mốc thời gian",
        "green": "Quy định / Chính sách mới",
        "red": "Lưu ý / Câu hỏi ôn tập",
    }
    if body.points:
        d.add_heading("I. Luận điểm cốt lõi", level=1)
        for idx, pt in enumerate(body.points, 1):
            d.add_paragraph(f"{idx}. {pt}")
    if body.metrics:
        d.add_heading("II. Con số, chỉ tiêu & mốc quan trọng", level=1)
        for m in body.metrics:
            d.add_paragraph(m, style="List Bullet")
    if body.bookmarks:
        d.add_heading("III. Các đoạn đánh dấu & ghi chú nghiên cứu", level=1)
        for idx, b in enumerate(body.bookmarks, 1):
            tag = color_names.get(str(b.get("color") or "yellow"), "Đánh dấu")
            chap = str(b.get("chapter") or "").strip()
            clock = str(b.get("clock") or "").strip()
            p_head = d.add_paragraph()
            run_h = p_head.add_run(f"#{idx} [{tag}]" + (f" — {chap}" if chap else "") + (f" ({clock})" if clock else ""))
            run_h.bold = True
            note = str(b.get("note") or "").strip()
            if note:
                p_note = d.add_paragraph()
                r_n = p_note.add_run(f"Ghi chú: {note}")
                r_n.italic = True
            txt = str(b.get("text") or "").strip()
            if txt:
                d.add_paragraph(f"“{txt}”")
    buf = _io.BytesIO()
    d.save(buf)
    return buf.getvalue()


@app.post("/api/export-docx", dependencies=[Depends(require_auth)])
async def export_docx_api(body: DocxExportIn):
    raw = await asyncio.to_thread(_build_docx_bytes, body)
    fname = _safe_name(f"De-cuong-{body.title}") + ".docx"
    return Response(
        content=raw,
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{urllib_parse_quote(fname)}"},
    )


def urllib_parse_quote(s: str) -> str:
    from urllib.parse import quote

    return quote(s)


def _share_sig(doc_id: str, space_uid: str = "owner") -> str:
    secret = _secret_bytes()
    payload = f"share-v1:{doc_id}" if space_uid == "owner" else f"share-v1:{space_uid}:{doc_id}"
    return hmac.new(secret, payload.encode(), hashlib.sha256).hexdigest()[:20]


@app.post("/api/share/{doc_id}")
async def create_share_link(doc_id: str, actor: dict = Depends(require_auth)):
    st = _store_for(actor)
    if st is None:
        raise HTTPException(400, "Bạn đang ở chế độ lưu riêng trên thiết bị; hãy tạo Tài khoản riêng (miễn phí) trong Cài đặt để tạo link chia sẻ bài đọc.")
    if not st.get_meta(doc_id):
        raise HTTPException(404, "Không tìm thấy tài liệu trên máy chủ")
    uid = actor["uid"]
    sig = _share_sig(doc_id, uid)
    return {"doc_id": doc_id, "sig": sig if uid == "owner" else f"{uid}~{sig}"}


@app.get("/api/share/{doc_id}")
async def get_shared_doc(doc_id: str, s: str = ""):
    uid, raw_sig = ("owner", s)
    if "~" in s:
        uid, raw_sig = s.split("~", 1)
    if not raw_sig or not hmac.compare_digest(raw_sig, _share_sig(doc_id, uid)):
        raise HTTPException(403, "Đường link chia sẻ không hợp lệ hoặc đã hết hiệu lực")
    st = store if uid == "owner" else store.get_space(uid)
    meta = st.get_meta(doc_id)
    content = await asyncio.to_thread(st.get_content, doc_id)
    if not meta or not content:
        raise HTTPException(404, "Tài liệu không còn tồn tại")
    safe_meta = {k: meta.get(k) for k in ("id", "title", "ext", "chars", "segCount", "cat", "series", "vol", "code", "sub")}
    return {"meta": safe_meta, "content": content}


@app.post("/api/share/{doc_id}/tts")
async def shared_doc_tts(doc_id: str, body: TTSIn, s: str = ""):
    uid, raw_sig = ("owner", s)
    if "~" in s:
        uid, raw_sig = s.split("~", 1)
    if not raw_sig or not hmac.compare_digest(raw_sig, _share_sig(doc_id, uid)):
        raise HTTPException(403, "Đường link chia sẻ không hợp lệ")
    try:
        audio, engine, words = await tts.synthesize(
            body.text, body.voice, _rate_str(body.rate), allow_fallback=body.fallback, attempts=3, tone=body.tone
        )
    except tts.TTSError as e:
        raise HTTPException(503, str(e)) from e
    return Response(
        content=audio,
        media_type="audio/mpeg",
        headers={
            "X-Engine": engine,
            "X-Words": json.dumps(words, separators=(",", ":")),
            "Access-Control-Expose-Headers": "X-Engine, X-Words",
            "Cache-Control": "private, max-age=86400",
        },
    )


# ----------------------------------------------------------------------------- TTS
class TTSIn(BaseModel):
    text: str = Field(..., max_length=3000)
    voice: str = tts.DEFAULT_VOICE
    rate: int = 0  # phần trăm, -50..+100
    tone: str = "normal"  # 'normal' | 'clear' | 'warm'
    fallback: bool = True  # False = chỉ dùng giọng Microsoft (chất lượng cao), lỗi thì báo để trình duyệt thử lại


def _rate_str(r: int) -> str:
    r = max(-50, min(100, int(r)))
    return f"{r:+d}%"


@app.post("/api/tts", dependencies=[Depends(require_auth)])
async def speak(body: TTSIn):
    try:
        audio, engine, words = await tts.synthesize(body.text, body.voice, _rate_str(body.rate),
                                                    allow_fallback=body.fallback, attempts=3, tone=body.tone)
    except tts.TTSError as e:
        raise HTTPException(503, str(e)) from e
    return Response(content=audio, media_type="audio/mpeg",
                    headers={"X-Engine": engine, "X-Words": json.dumps(words, separators=(",", ":")),
                             "Access-Control-Expose-Headers": "X-Engine, X-Words",
                             "Cache-Control": "private, max-age=86400"})


class SpeechTextIn(BaseModel):
    texts: list[str] = Field(..., max_length=50)
    voice: str = "vi-VN-HoaiMyNeural"


@app.post("/api/speechtext", dependencies=[Depends(require_auth)])
async def speech_text(body: SpeechTextIn):
    """Chuẩn hoá văn bản để giọng đọc trên thiết bị đọc đúng (viết tắt, số hiệu văn bản, ngày tháng...)."""
    from .speechnorm import prepare

    v = body.voice if body.voice.startswith(("vi", "en")) else "vi-VN"
    return {"texts": [prepare(t[:3000], v) or t for t in body.texts]}


# ----------------------------------------------------------------------------- export MP3
class ExportIn(BaseModel):
    title: str = "tai-lieu"
    texts: list[str] = Field(..., max_length=60000)
    voices: list[str] | None = None
    voice: str = tts.DEFAULT_VOICE
    rate: int = 0
    tone: str = "normal"


def _safe_name(s: str) -> str:
    s = re.sub(r'[\\/:*?"<>|\r\n]+', " ", s).strip()
    return (s[:80] or "tai-lieu")


@app.post("/api/export")
async def export_mp3(body: ExportIn, actor: dict = Depends(require_auth)):
    texts = [t.strip() for t in body.texts if t and t.strip()]
    if not texts:
        raise HTTPException(400, "Không có nội dung")
    total_chars = sum(len(t) for t in texts)
    if total_chars > 2_500_000:
        raise HTTPException(413, "Nội dung quá dài để xuất 1 lần, hãy xuất theo từng chương.")
    job = _new_job("export", uid=actor["uid"])
    out = WORK_DIR / f"{job['id']}.mp3"
    job["file"] = str(out)
    job["filename"] = _safe_name(body.title) + ".mp3"
    rate = _rate_str(body.rate)

    async def run():
        try:
            n = len(texts)
            results: dict[int, bytes] = {}
            next_write = 0
            done = 0
            sem = asyncio.Semaphore(4 if tts.USE_REMOTE_CLUSTER else 2)

            async def one(i: int):
                nonlocal done
                v_i = (body.voices[i] if (body.voices and i < len(body.voices) and body.voices[i]) else body.voice)
                async with sem:
                    # không dùng giọng dự phòng để file MP3 đồng nhất
                    audio, _, _ = await tts.synthesize(texts[i], v_i, rate, allow_fallback=False, attempts=8, tone=body.tone)
                results[i] = audio
                done += 1
                job["progress"] = round(done / n * 0.99, 3)
                job["message"] = f"Đang tạo âm thanh {done}/{n} đoạn..."

            with open(out, "wb") as f:
                tasks = [asyncio.create_task(one(i)) for i in range(n)]
                try:
                    for t in asyncio.as_completed(tasks):
                        await t
                        while next_write in results:
                            f.write(results.pop(next_write))
                            next_write += 1
                except Exception:
                    for t in tasks:
                        t.cancel()
                    raise
            job["status"], job["progress"], job["message"] = "done", 1.0, "Xong"
            job["result"] = {"size": out.stat().st_size}
        except Exception as e:  # noqa: BLE001
            log.exception("export failed")
            job["status"], job["error"] = "error", f"Xuất MP3 thất bại: {e}"

    asyncio.create_task(run())
    return {"job_id": job["id"]}


@app.get("/api/export/{jid}/download")
async def export_download(jid: str, t: str = ""):
    actor = _resolve_token(t)
    if actor is None:
        raise HTTPException(401, "Cần đăng nhập")
    job = JOBS.get(jid)
    if not job or job.get("uid") != actor["uid"] or job["status"] != "done" or not job.get("file") or not os.path.exists(job["file"]):
        raise HTTPException(404, "File không còn, hãy xuất lại")
    return FileResponse(job["file"], media_type="audio/mpeg", filename=job["filename"])


# ----------------------------------------------------------------------------- static & đường dẫn /congcu tách biệt
@app.get("/congcu")
@app.get("/congcu/")
@app.get("/cong-cu")
@app.get("/cong-cu/")
async def congcu_entry():
    """Đường dẫn công cụ chia sẻ độc lập hoàn toàn (/congcu) dành cho người khác dùng riêng, tách rời 100% khỏi đường dẫn gốc (/) của chủ kho."""
    return FileResponse(STATIC / "index.html", media_type="text/html")


@app.middleware("http")
async def no_cache_shell(request: Request, call_next):
    resp = await call_next(request)
    # Gắn chữ ký xác thực ứng dụng để Service Worker và trình duyệt phân biệt với trang chờ "WELCOME TO RENDER" khi máy chủ đang thức dậy
    resp.headers["X-App"] = "nghe-tai-lieu"
    p = request.url.path.rstrip("/") or "/"
    if p in ("/", "/congcu", "/cong-cu") or p.endswith((".html", ".js", ".css", ".webmanifest")):
        resp.headers["Cache-Control"] = "no-cache"
    return resp


@app.exception_handler(HTTPException)
async def http_exc(_req: Request, exc: HTTPException):
    return JSONResponse({"detail": exc.detail}, status_code=exc.status_code, headers={"X-App": "nghe-tai-lieu"})


app.mount("/", StaticFiles(directory=STATIC, html=True), name="static")
