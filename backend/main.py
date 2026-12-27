
from __future__ import annotations
import hashlib, json, os, tempfile, uuid
from pathlib import Path
from typing import Optional
from fastapi import FastAPI, UploadFile, File, Form, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from backend.config import MAX_UPLOAD_BYTES, DATA_DIR, get_active_ai_provider
from backend.services.db import init_db, save_test_record, list_tests, get_test_detail, delete_test, export_full_backup, import_backup, replace_analytics_cache, log_upload, find_duplicate_by_hash
from backend.services.extractor import extract_document_local, compute_sha256

APP_ROOT = Path(__file__).resolve().parents[1]
UPLOAD_DIR = DATA_DIR / "uploads"
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
app = FastAPI(title="IELTS Progress Hub API", version="4.0.0")
app.add_middleware(CORSMiddleware, allow_origins=["http://localhost:8000","http://127.0.0.1:8000"], allow_credentials=True, allow_methods=["*"], allow_headers=["*"])
app.mount("/static", StaticFiles(directory=APP_ROOT / "frontend"), name="static")

@app.on_event("startup")
def startup():
    init_db()

@app.get("/")
def home():
    return FileResponse(APP_ROOT / "frontend" / "index.html")

@app.get("/api/health")
def health():
    return {"status":"ok","version":"4.0.0","ai":get_active_ai_provider()}

@app.get("/api/tests")
def tests(skill: Optional[str] = None):
    return {"items": list_tests(skill=skill)}

@app.get("/api/tests/{test_id}")
def test_detail(test_id: str):
    item = get_test_detail(test_id)
    if not item: raise HTTPException(404, "Không tìm thấy bài làm")
    return item

@app.delete("/api/tests/{test_id}")
def remove_test(test_id: str):
    if not delete_test(test_id): raise HTTPException(404, "Không tìm thấy bài làm")
    return {"deleted": True}

@app.post("/api/extract")
async def extract(file: UploadFile = File(...), skill_override: str = Form("auto"), consent_external_ai: bool = Form(False)):
    suffix = Path(file.filename or "").suffix.lower()
    if suffix not in {".pdf",".docx",".txt"}: raise HTTPException(415, "Chỉ hỗ trợ PDF, DOCX và TXT.")
    data = await file.read()
    if not data: raise HTTPException(400, "File trống.")
    if len(data) > MAX_UPLOAD_BYTES: raise HTTPException(413, f"File vượt giới hạn {MAX_UPLOAD_BYTES//(1024*1024)} MB.")
    digest = hashlib.sha256(data).hexdigest()
    duplicate = find_duplicate_by_hash(digest)
    if duplicate: return {"duplicate": True, "existing": duplicate, "message":"File này đã được nhập trước đó."}
    temp_path = UPLOAD_DIR / f"{uuid.uuid4().hex}{suffix}"
    temp_path.write_bytes(data)
    try:
        record = extract_document_local(temp_path, None if skill_override == "auto" else skill_override)
        record["file_name"] = file.filename
        record["file_hash"] = digest
        record["consent_external_ai"] = bool(consent_external_ai)
        record["extraction_engine"] = "local_layout_verifier"
        log_upload(file.filename or "upload", digest, file.content_type, len(data), consent_external_ai, "local_layout_verifier", "extracted")
        return {"duplicate":False,"record":record}
    except Exception as exc:
        log_upload(file.filename or "upload", digest, file.content_type, len(data), consent_external_ai, "local_layout_verifier", "failed", str(exc)[:500])
        raise HTTPException(422, f"Không thể trích xuất file: {str(exc)[:300]}")
    finally:
        try: temp_path.unlink(missing_ok=True)
        except Exception: pass

class SaveRecord(BaseModel):
    record: dict

@app.post("/api/tests")
def create_test(body: SaveRecord):
    record = body.record
    required = {"skill","test_name","test_date"}
    if not required.issubset(record): raise HTTPException(400, "Thiếu thông tin kỹ năng, tên bài hoặc ngày làm.")
    if record["skill"] not in {"reading","listening","writing","speaking"}: raise HTTPException(400,"Kỹ năng không hợp lệ.")
    saved = save_test_record(record)
    return saved

@app.get("/api/analytics")
def analytics():
    items = list_tests()
    skills = {}
    for skill in ("listening","reading","writing","speaking"):
        rows=[x for x in items if x.get("skill")==skill]
        bands=[x.get("reported_band") for x in rows if x.get("reported_band") is not None]
        skills[skill]={"count":len(rows),"latest_band":bands[0] if bands else None,"average_band":round(sum(bands)/len(bands),1) if bands else None}
    total=sum(x.get("total_questions") or 0 for x in items)
    correct=sum(x.get("raw_correct") or 0 for x in items)
    return {"skills":skills,"total_tests":len(items),"accuracy":round(correct/total*100,1) if total else None,"recent":items[:6]}

@app.get("/api/backup")
def backup():
    return export_full_backup()

@app.post("/api/restore")
def restore(payload: dict):
    return import_backup(payload)

app.mount("/uploads", StaticFiles(directory=UPLOAD_DIR), name="uploads")
