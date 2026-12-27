import os
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.getenv("DATA_DIR", str(ROOT_DIR / "data")))
DATA_DIR.mkdir(parents=True, exist_ok=True)

DB_PATH = Path(os.getenv("DB_PATH", str(DATA_DIR / "ielts_progress.db")))
DATABASE_URL = os.getenv("DATABASE_URL", "").strip()
MAX_UPLOAD_MB = int(os.getenv("MAX_UPLOAD_MB", "25"))
MAX_UPLOAD_BYTES = MAX_UPLOAD_MB * 1024 * 1024

# AI Provider Configuration (SERVER-SIDE ONLY - NEVER expose to frontend)
AI_PROVIDER = os.getenv("AI_PROVIDER", "auto").strip().lower()  # auto | gemini | openai | anthropic | local_only
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-2.5-flash").strip()
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "").strip()
OPENAI_MODEL = os.getenv("OPENAI_MODEL", "gpt-4o").strip()
OPENAI_BASE_URL = os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1").strip().rstrip("/")
ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY", "").strip()
ANTHROPIC_MODEL = os.getenv("ANTHROPIC_MODEL", "claude-sonnet-4-20250514").strip()

ENABLE_AUDIO_TRANSCRIPTION = os.getenv("ENABLE_AUDIO_TRANSCRIPTION", "false").lower() == "true"
ALLOWED_ORIGINS = [o.strip() for o in os.getenv("ALLOWED_ORIGINS", "http://localhost:8000,http://127.0.0.1:8000").split(",") if o.strip()]

def get_active_ai_provider() -> dict:
    """Returns non-secret provider metadata safe to expose to the frontend."""
    if AI_PROVIDER == "local_only":
        return {"mode": "local_only", "configured": False, "provider": "local_layout_verifier", "model": None, "external_data_transfer": False}
    if AI_PROVIDER in ("gemini", "auto") and GEMINI_API_KEY:
        return {"mode": "hybrid_ai", "configured": True, "provider": "gemini", "model": GEMINI_MODEL, "external_data_transfer": True}
    if AI_PROVIDER in ("openai", "auto") and OPENAI_API_KEY:
        return {"mode": "hybrid_ai", "configured": True, "provider": "openai", "model": OPENAI_MODEL, "external_data_transfer": True}
    if AI_PROVIDER in ("anthropic", "auto") and ANTHROPIC_API_KEY:
        return {"mode": "hybrid_ai", "configured": True, "provider": "anthropic", "model": ANTHROPIC_MODEL, "external_data_transfer": True}
    return {"mode": "local_fallback", "configured": False, "provider": "local_layout_verifier", "model": None, "external_data_transfer": False}
