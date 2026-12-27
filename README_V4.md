# IELTS Progress Hub v4 — integrated application (foundation build)

This build connects the existing extraction/database modules to a FastAPI backend and a responsive Vietnamese web interface. It intentionally starts with a fresh database; **no v3 history migration is performed**.

## Included now
- FastAPI application and JSON API.
- Responsive dashboard for Listening, Reading, Writing, Speaking.
- Upload PDF/DOCX/TXT, local extraction, review/edit extracted answers, then save.
- Manual Writing/Speaking score and feedback entry.
- Test history, detail view, delete, analytics summary.
- JSON backup and restore.
- SQLite persistence; upload size limit; SHA-256 duplicate detection.
- API key configuration remains server-side only.

## Not yet included
- AI semantic analysis / automated Writing or Speaking scoring.
- Audio upload/transcription and pronunciation evaluation.
- User accounts, cloud hosting, multi-device sync.
- Broad validation against all third-party PDF templates. Cambridge 21 Engnovate Reading is the current regression fixture.

## Run on Windows
1. Install Python 3.10+.
2. Extract this ZIP.
3. Open Command Prompt in the extracted `ielts_progress_hub_v4_app` folder.
4. Run:

```bat
python -m venv .venv
.venv\Scripts\activate
python -m pip install -r requirements.txt
python -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
```
5. Open `http://127.0.0.1:8000`.

## Run on macOS/Linux

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
```

Then open `http://127.0.0.1:8000`.

## Data and privacy
- SQLite database and uploaded-file processing directory are created under `data/` by default.
- Override `DATA_DIR`, `DB_PATH`, and `MAX_UPLOAD_MB` with environment variables.
- Uploaded files are processed locally and temporary upload copies are deleted after extraction.
- This build does not send documents to an AI provider. `consent_external_ai` is recorded for future opt-in integration but does not trigger any external call.
- Do not expose this local development server to the public internet without authentication, HTTPS, rate limiting, and deployment hardening.

## API quick reference
- `GET /api/health`
- `GET /api/tests?skill=reading`
- `GET /api/tests/{id}`
- `POST /api/extract` (multipart: `file`, optional `skill_override`)
- `POST /api/tests` (JSON `{ "record": { ... } }`)
- `DELETE /api/tests/{id}`
- `GET /api/analytics`
- `GET /api/backup`
- `POST /api/restore`

## Regression tests
From project root:

```bash
python tests/test_cam21_extraction.py "path/to/Cam 21 test 1 (21-12).pdf"
python tests/test_db_integrity.py
python tests/test_v3_migration.py
```

The v3 migration test remains in the repository as a legacy module test, but the application does not run migration on startup and starts with a new empty database.
