"""SQLite persistent database layer for IELTS Progress Hub v4."""
import json
import re
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from backend.config import DATABASE_URL, DB_PATH


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class _PostgresConnWrapper:
    """Thin adapter so psycopg connections match the sqlite3 API used in this module."""

    def __init__(self, conn: Any) -> None:
        self._conn = conn

    def execute(self, sql: str, params: Any = None) -> Any:
        pg_sql = sql.replace("?", "%s")
        if params is None:
            return self._conn.execute(pg_sql)
        return self._conn.execute(pg_sql, params)

    def executescript(self, sql: str) -> None:
        for stmt in sql.split(";"):
            cleaned = stmt.strip()
            if cleaned:
                self._conn.execute(cleaned)


@contextmanager
def get_conn(db_path: Optional[Path] = None):
    if db_path is None and DATABASE_URL:
        import psycopg
        from psycopg.rows import dict_row

        conn = psycopg.connect(DATABASE_URL, row_factory=dict_row, connect_timeout=15)
        try:
            yield _PostgresConnWrapper(conn)
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
        return

    path = Path(db_path or DB_PATH)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA journal_mode = WAL;")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS tests (
    id TEXT PRIMARY KEY,
    skill TEXT NOT NULL CHECK (skill IN ('reading','listening','writing','speaking')),
    source_platform TEXT NOT NULL DEFAULT 'Unknown',
    test_name TEXT NOT NULL,
    test_date TEXT NOT NULL,
    duration_seconds INTEGER,
    raw_correct INTEGER,
    total_questions INTEGER,
    reported_band REAL,
    calculated_band REAL,
    band_source TEXT NOT NULL DEFAULT 'unknown',
    task_type TEXT,
    course_material TEXT,
    topic TEXT,
    is_revision_of TEXT REFERENCES tests(id) ON DELETE SET NULL,
    pronunciation_evaluable INTEGER DEFAULT 0,
    extraction_engine TEXT NOT NULL DEFAULT 'local_layout_verifier',
    extraction_confidence TEXT NOT NULL DEFAULT 'medium',
    needs_verification INTEGER NOT NULL DEFAULT 0,
    verification_summary TEXT,
    file_name TEXT,
    file_hash TEXT,
    notes TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_tests_skill_date ON tests(skill, test_date DESC);
CREATE INDEX IF NOT EXISTS idx_tests_hash ON tests(file_hash);

CREATE TABLE IF NOT EXISTS questions (
    id TEXT PRIMARY KEY,
    test_id TEXT NOT NULL REFERENCES tests(id) ON DELETE CASCADE,
    passage_or_section INTEGER NOT NULL,
    question_number INTEGER NOT NULL,
    question_type TEXT NOT NULL,
    question_subtype TEXT,
    selected_answer TEXT,
    correct_answer TEXT,
    is_correct INTEGER,
    mark_detected TEXT,
    error_category TEXT,
    error_cause TEXT,
    error_cause_confidence TEXT DEFAULT 'uncertain',
    verification_status TEXT NOT NULL DEFAULT 'verified',
    verification_note TEXT,
    UNIQUE(test_id, question_number)
);

CREATE INDEX IF NOT EXISTS idx_questions_type ON questions(question_type, is_correct);
CREATE INDEX IF NOT EXISTS idx_questions_test ON questions(test_id);

CREATE TABLE IF NOT EXISTS criterion_scores (
    id TEXT PRIMARY KEY,
    test_id TEXT NOT NULL REFERENCES tests(id) ON DELETE CASCADE,
    criterion_code TEXT NOT NULL CHECK (criterion_code IN ('TA','TR','CC','LR','GRA','FC','PR')),
    score REAL NOT NULL CHECK (score >= 0 AND score <= 9),
    score_source TEXT NOT NULL CHECK (score_source IN ('teacher','ai_estimate')),
    evidence_note TEXT
);

CREATE INDEX IF NOT EXISTS idx_criteria_test ON criterion_scores(test_id);

CREATE TABLE IF NOT EXISTS feedback_issues (
    id TEXT PRIMARY KEY,
    test_id TEXT NOT NULL REFERENCES tests(id) ON DELETE CASCADE,
    category TEXT NOT NULL,
    severity TEXT NOT NULL DEFAULT 'medium',
    evidence_summary TEXT NOT NULL,
    targeted_exercise TEXT,
    source_type TEXT NOT NULL DEFAULT 'teacher',
    part_or_task TEXT
);

CREATE TABLE IF NOT EXISTS weakness_patterns (
    id TEXT PRIMARY KEY,
    skill TEXT NOT NULL,
    category TEXT NOT NULL,
    subtype TEXT,
    occurrences INTEGER NOT NULL DEFAULT 0,
    total_attempts INTEGER NOT NULL DEFAULT 0,
    error_rate REAL NOT NULL DEFAULT 0.0,
    tests_json TEXT NOT NULL DEFAULT '[]',
    dates_json TEXT NOT NULL DEFAULT '[]',
    previous_rate REAL,
    recent_rate REAL,
    trend_status TEXT NOT NULL DEFAULT 'insufficient_data',
    impact_score REAL NOT NULL DEFAULT 0.0,
    confidence TEXT NOT NULL DEFAULT 'low',
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS recommendations (
    id TEXT PRIMARY KEY,
    priority_rank INTEGER NOT NULL,
    skill TEXT NOT NULL,
    target_area TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'active',
    reason TEXT NOT NULL,
    evidence_json TEXT NOT NULL DEFAULT '[]',
    exercise TEXT NOT NULL,
    focus TEXT,
    evaluation_metric TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS upload_audit_log (
    id TEXT PRIMARY KEY,
    file_name TEXT NOT NULL,
    file_sha256 TEXT,
    mime_type TEXT,
    size_bytes INTEGER,
    consent_external_ai INTEGER NOT NULL DEFAULT 0,
    engine_used TEXT NOT NULL,
    status TEXT NOT NULL,
    error_message TEXT,
    created_at TEXT NOT NULL
);
"""


def init_db(db_path: Optional[Path] = None) -> None:
    with get_conn(db_path) as conn:
        conn.executescript(SCHEMA_SQL)


def log_upload(
    file_name: str,
    file_sha256: Optional[str],
    mime_type: Optional[str],
    size_bytes: Optional[int],
    consent_external_ai: bool,
    engine_used: str,
    status: str,
    error_message: Optional[str] = None,
    db_path: Optional[Path] = None,
) -> str:
    log_id = str(uuid.uuid4())
    with get_conn(db_path) as conn:
        conn.execute(
            """INSERT INTO upload_audit_log
               (id, file_name, file_sha256, mime_type, size_bytes, consent_external_ai, engine_used, status, error_message, created_at)
               VALUES (?,?,?,?,?,?,?,?,?,?)""",
            (log_id, file_name, file_sha256, mime_type, size_bytes, 1 if consent_external_ai else 0, engine_used, status, error_message, _now_iso()),
        )
    return log_id


def find_duplicate_by_hash(file_hash: str, db_path: Optional[Path] = None) -> Optional[Dict[str, Any]]:
    if not file_hash:
        return None
    with get_conn(db_path) as conn:
        row = conn.execute(
            "SELECT id, test_name, test_date, skill, source_platform FROM tests WHERE file_hash = ? LIMIT 1",
            (file_hash,),
        ).fetchone()
        return dict(row) if row else None


def save_test_record(payload: Dict[str, Any], db_path: Optional[Path] = None) -> Dict[str, Any]:
    """Persists a complete structured test/assessment record atomically."""
    test_id = payload.get("id") or str(uuid.uuid4())
    now = _now_iso()
    questions = payload.get("questions") or []
    criterion_scores = payload.get("criterion_scores") or []
    feedback_issues = payload.get("feedback_issues") or []

    with get_conn(db_path) as conn:
        existing = conn.execute("SELECT id, band_source, reported_band FROM tests WHERE id = ?", (test_id,)).fetchone()
        if existing:
            # Never silently overwrite a teacher-assigned score with an AI estimate
            if existing["band_source"] == "teacher" and payload.get("band_source") == "ai_estimate":
                payload["reported_band"] = existing["reported_band"]
                payload["band_source"] = "teacher"
            conn.execute(
                """UPDATE tests SET
                   skill=?, source_platform=?, test_name=?, test_date=?, duration_seconds=?,
                   raw_correct=?, total_questions=?, reported_band=?, calculated_band=?, band_source=?,
                   task_type=?, course_material=?, topic=?, is_revision_of=?, pronunciation_evaluable=?,
                   extraction_engine=?, extraction_confidence=?, needs_verification=?, verification_summary=?,
                   file_name=?, file_hash=?, notes=?, updated_at=?
                   WHERE id=?""",
                (
                    payload["skill"],
                    payload.get("source_platform") or "Unknown",
                    payload.get("test_name") or "Untitled Test",
                    payload.get("test_date") or now[:10],
                    payload.get("duration_seconds"),
                    payload.get("raw_correct"),
                    payload.get("total_questions"),
                    payload.get("reported_band"),
                    payload.get("calculated_band"),
                    payload.get("band_source") or "unknown",
                    payload.get("task_type"),
                    payload.get("course_material"),
                    payload.get("topic"),
                    payload.get("is_revision_of"),
                    1 if payload.get("pronunciation_evaluable") else 0,
                    payload.get("extraction_engine") or "manual",
                    payload.get("extraction_confidence") or "medium",
                    1 if payload.get("needs_verification") else 0,
                    payload.get("verification_summary"),
                    payload.get("file_name"),
                    payload.get("file_hash"),
                    payload.get("notes"),
                    now,
                    test_id,
                ),
            )
            conn.execute("DELETE FROM questions WHERE test_id=?", (test_id,))
            # Protect existing teacher criterion scores from AI overwrite
            if payload.get("preserve_teacher_scores", True):
                conn.execute("DELETE FROM criterion_scores WHERE test_id=? AND score_source != 'teacher'", (test_id,))
                teacher_codes = {
                    r["criterion_code"]
                    for r in conn.execute("SELECT criterion_code FROM criterion_scores WHERE test_id=? AND score_source='teacher'", (test_id,)).fetchall()
                }
            else:
                conn.execute("DELETE FROM criterion_scores WHERE test_id=?", (test_id,))
                teacher_codes = set()
            conn.execute("DELETE FROM feedback_issues WHERE test_id=?", (test_id,))
        else:
            teacher_codes = set()
            conn.execute(
                """INSERT INTO tests (
                   id, skill, source_platform, test_name, test_date, duration_seconds,
                   raw_correct, total_questions, reported_band, calculated_band, band_source,
                   task_type, course_material, topic, is_revision_of, pronunciation_evaluable,
                   extraction_engine, extraction_confidence, needs_verification, verification_summary,
                   file_name, file_hash, notes, created_at, updated_at
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    test_id,
                    payload["skill"],
                    payload.get("source_platform") or "Unknown",
                    payload.get("test_name") or "Untitled Test",
                    payload.get("test_date") or now[:10],
                    payload.get("duration_seconds"),
                    payload.get("raw_correct"),
                    payload.get("total_questions"),
                    payload.get("reported_band"),
                    payload.get("calculated_band"),
                    payload.get("band_source") or "unknown",
                    payload.get("task_type"),
                    payload.get("course_material"),
                    payload.get("topic"),
                    payload.get("is_revision_of"),
                    1 if payload.get("pronunciation_evaluable") else 0,
                    payload.get("extraction_engine") or "manual",
                    payload.get("extraction_confidence") or "medium",
                    1 if payload.get("needs_verification") else 0,
                    payload.get("verification_summary"),
                    payload.get("file_name"),
                    payload.get("file_hash"),
                    payload.get("notes"),
                    now,
                    now,
                ),
            )

        for q in questions:
            is_c = None if q.get("is_correct") is None else (1 if q.get("is_correct") else 0)
            conn.execute(
                """INSERT INTO questions (
                   id, test_id, passage_or_section, question_number, question_type, question_subtype,
                   selected_answer, correct_answer, is_correct, mark_detected,
                   error_category, error_cause, error_cause_confidence, verification_status, verification_note
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    str(uuid.uuid4()),
                    test_id,
                    int(q.get("passage_or_section") or 1),
                    int(q["question_number"]),
                    q.get("question_type") or "Unknown",
                    q.get("question_subtype"),
                    q.get("selected_answer"),
                    q.get("correct_answer"),
                    is_c,
                    q.get("mark_detected"),
                    q.get("error_category"),
                    q.get("error_cause"),
                    q.get("error_cause_confidence") or "uncertain",
                    q.get("verification_status") or "verified",
                    q.get("verification_note"),
                ),
            )

        for cs in criterion_scores:
            code = cs["criterion_code"]
            # Existing teacher scores are authoritative. Do not append a second
            # row for the same criterion, regardless of the incoming source.
            if payload.get("preserve_teacher_scores", True) and code in teacher_codes:
                continue
            conn.execute(
                """INSERT INTO criterion_scores (id, test_id, criterion_code, score, score_source, evidence_note)
                   VALUES (?,?,?,?,?,?)""",
                (
                    str(uuid.uuid4()),
                    test_id,
                    code,
                    float(cs["score"]),
                    cs.get("score_source") or "teacher",
                    cs.get("evidence_note"),
                ),
            )

        for fi in feedback_issues:
            conn.execute(
                """INSERT INTO feedback_issues (id, test_id, category, severity, evidence_summary, targeted_exercise, source_type, part_or_task)
                   VALUES (?,?,?,?,?,?,?,?)""",
                (
                    str(uuid.uuid4()),
                    test_id,
                    fi["category"],
                    fi.get("severity") or "medium",
                    fi["evidence_summary"],
                    fi.get("targeted_exercise"),
                    fi.get("source_type") or "teacher",
                    fi.get("part_or_task"),
                ),
            )

    return get_test_detail(test_id, db_path)


def list_tests(skill: Optional[str] = None, db_path: Optional[Path] = None) -> List[Dict[str, Any]]:
    with get_conn(db_path) as conn:
        if skill:
            rows = conn.execute(
                "SELECT * FROM tests WHERE skill = ? ORDER BY test_date DESC, created_at DESC", (skill,)
            ).fetchall()
        else:
            rows = conn.execute("SELECT * FROM tests ORDER BY test_date DESC, created_at DESC").fetchall()
        results = []
        for r in rows:
            d = dict(r)
            d["needs_verification"] = bool(d["needs_verification"])
            d["pronunciation_evaluable"] = bool(d["pronunciation_evaluable"])
            d["criterion_scores"] = [
                dict(c) for c in conn.execute("SELECT criterion_code, score, score_source, evidence_note FROM criterion_scores WHERE test_id=?", (d["id"],)).fetchall()
            ]
            d["feedback_count"] = conn.execute("SELECT COUNT(*) AS cnt FROM feedback_issues WHERE test_id=?", (d["id"],)).fetchone()["cnt"]
            d["incorrect_count"] = conn.execute("SELECT COUNT(*) AS cnt FROM questions WHERE test_id=? AND is_correct=0", (d["id"],)).fetchone()["cnt"]
            d["flagged_count"] = conn.execute("SELECT COUNT(*) AS cnt FROM questions WHERE test_id=? AND verification_status != 'verified'", (d["id"],)).fetchone()["cnt"]
            results.append(d)
        return results


def get_test_detail(test_id: str, db_path: Optional[Path] = None) -> Optional[Dict[str, Any]]:
    with get_conn(db_path) as conn:
        row = conn.execute("SELECT * FROM tests WHERE id = ?", (test_id,)).fetchone()
        if not row:
            return None
        d = dict(row)
        d["needs_verification"] = bool(d["needs_verification"])
        d["pronunciation_evaluable"] = bool(d["pronunciation_evaluable"])
        qs = [dict(q) for q in conn.execute("SELECT * FROM questions WHERE test_id=? ORDER BY question_number ASC", (test_id,)).fetchall()]
        for q in qs:
            q["is_correct"] = None if q["is_correct"] is None else bool(q["is_correct"])
        d["questions"] = qs
        d["criterion_scores"] = [
            dict(c) for c in conn.execute("SELECT * FROM criterion_scores WHERE test_id=?", (test_id,)).fetchall()
        ]
        d["feedback_issues"] = [
            dict(f) for f in conn.execute("SELECT * FROM feedback_issues WHERE test_id=?", (test_id,)).fetchall()
        ]
        return d


def delete_test(test_id: str, db_path: Optional[Path] = None) -> bool:
    with get_conn(db_path) as conn:
        cur = conn.execute("DELETE FROM tests WHERE id = ?", (test_id,))
        return cur.rowcount > 0


def replace_analytics_cache(weakness_patterns: List[Dict[str, Any]], recommendations: List[Dict[str, Any]], db_path: Optional[Path] = None) -> None:
    now = _now_iso()
    with get_conn(db_path) as conn:
        conn.execute("DELETE FROM weakness_patterns")
        conn.execute("DELETE FROM recommendations")
        for wp in weakness_patterns:
            conn.execute(
                """INSERT INTO weakness_patterns
                   (id, skill, category, subtype, occurrences, total_attempts, error_rate,
                    tests_json, dates_json, previous_rate, recent_rate, trend_status, impact_score, confidence, updated_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    str(uuid.uuid4()),
                    wp["skill"],
                    wp["category"],
                    wp.get("subtype"),
                    wp["occurrences"],
                    wp["total_attempts"],
                    wp["error_rate"],
                    json.dumps(wp.get("tests", [])),
                    json.dumps(wp.get("dates", [])),
                    wp.get("previous_rate"),
                    wp.get("recent_rate"),
                    wp["trend_status"],
                    wp.get("impact_score", 0.0),
                    wp.get("confidence", "medium"),
                    now,
                ),
            )
        for rec in recommendations:
            conn.execute(
                """INSERT INTO recommendations
                   (id, priority_rank, skill, target_area, status, reason, evidence_json, exercise, focus, evaluation_metric, updated_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    str(uuid.uuid4()),
                    rec["priority_rank"],
                    rec["skill"],
                    rec["target_area"],
                    rec.get("status", "active"),
                    rec["reason"],
                    json.dumps(rec.get("evidence", [])),
                    rec["exercise"],
                    rec.get("focus"),
                    rec["evaluation_metric"],
                    now,
                ),
            )


def export_full_backup(db_path: Optional[Path] = None) -> Dict[str, Any]:
    tests = [get_test_detail(t["id"], db_path) for t in list_tests(db_path=db_path)]
    with get_conn(db_path) as conn:
        audit = [dict(r) for r in conn.execute("SELECT * FROM upload_audit_log ORDER BY created_at DESC").fetchall()]
        weakness_patterns = [dict(r) for r in conn.execute("SELECT * FROM weakness_patterns").fetchall()]
        recommendations = [dict(r) for r in conn.execute("SELECT * FROM recommendations").fetchall()]
    return {
        "schema_version": "4.1",
        "exported_at": _now_iso(),
        "tests": tests,
        "upload_audit_log": audit,
        "weakness_patterns": weakness_patterns,
        "recommendations": recommendations,
    }


def import_backup(backup: Dict[str, Any], db_path: Optional[Path] = None) -> Dict[str, Any]:
    """Imports v4 backup JSON or legacy v3 localStorage JSON ({entries:[...]}) without losing existing data."""
    imported = 0
    skipped = 0

    if isinstance(backup.get("tests"), list):
        existing_ids = {t["id"] for t in list_tests(db_path=db_path)}
        for t in backup["tests"]:
            if not isinstance(t, dict) or not t.get("skill"):
                skipped += 1
                continue
            if t.get("id") in existing_ids:
                skipped += 1
                continue
            save_test_record(t, db_path)
            imported += 1
        # Restore audit history without duplicating rows on repeated imports.
        with get_conn(db_path) as conn:
            for item in backup.get("upload_audit_log", []):
                if not isinstance(item, dict) or not item.get("id"):
                    continue
                columns = [
                    "id", "file_name", "file_sha256", "mime_type", "size_bytes",
                    "consent_external_ai", "engine_used", "status", "error_message", "created_at",
                ]
                if all(k in item for k in columns):
                    conn.execute(
                        f"INSERT INTO upload_audit_log ({','.join(columns)}) VALUES ({','.join(['?'] * len(columns))}) ON CONFLICT (id) DO NOTHING",
                        tuple(item[k] for k in columns),
                    )
        # Analytics are derived, but preserving the exported snapshot makes a
        # backup self-contained and avoids an empty dashboard after restore.
        wp = []
        for item in backup.get("weakness_patterns", []):
            if not isinstance(item, dict):
                continue
            try:
                wp.append({
                    "skill": item["skill"], "category": item["category"],
                    "subtype": item.get("subtype"), "occurrences": item["occurrences"],
                    "total_attempts": item["total_attempts"], "error_rate": item["error_rate"],
                    "tests": json.loads(item.get("tests_json", "[]")),
                    "dates": json.loads(item.get("dates_json", "[]")),
                    "previous_rate": item.get("previous_rate"), "recent_rate": item.get("recent_rate"),
                    "trend_status": item["trend_status"], "impact_score": item.get("impact_score", 0.0),
                    "confidence": item.get("confidence", "low"),
                })
            except (KeyError, TypeError, ValueError, json.JSONDecodeError):
                continue
        recs = []
        for item in backup.get("recommendations", []):
            if not isinstance(item, dict):
                continue
            try:
                recs.append({
                    "priority_rank": item["priority_rank"], "skill": item["skill"],
                    "target_area": item["target_area"], "status": item.get("status", "active"),
                    "reason": item["reason"], "evidence": json.loads(item.get("evidence_json", "[]")),
                    "exercise": item["exercise"], "focus": item.get("focus"),
                    "evaluation_metric": item["evaluation_metric"],
                })
            except (KeyError, TypeError, ValueError, json.JSONDecodeError):
                continue
        if wp or recs:
            replace_analytics_cache(wp, recs, db_path)
    elif isinstance(backup.get("entries"), list):
        # Legacy v3 localStorage migration
        return migrate_v3_entries(backup["entries"], db_path)
    else:
        raise ValueError("Unsupported backup JSON format. Expected {tests:[...]} or legacy v3 {entries:[...]}.")

    return {"imported": imported, "skipped": skipped}


def migrate_v3_entries(entries: List[Dict[str, Any]], db_path: Optional[Path] = None) -> Dict[str, Any]:
    """Migrates legacy IELTS_Progress_Hub_v3 localStorage entries losslessly."""
    imported = 0
    skipped = 0
    existing_ids = {t["id"] for t in list_tests(db_path=db_path)}

    # v3 stored four positional criteria values but did not store a separate
    # task_type. Its first Writing field was labelled "TR / TA", so the exact
    # criterion is only recoverable when the legacy record name explicitly
    # identifies Task 1 or Task 2. Never silently assume TR.
    criteria_map_by_skill = {
        "speaking": ["FC", "LR", "GRA", "PR"],
    }

    def infer_writing_task_type(entry: Dict[str, Any]) -> Optional[str]:
        candidates = " ".join(str(entry.get(k) or "") for k in ("task_type", "label", "fileName"))
        # Require an explicit Task 1 / Task 2 token, not a bare digit.
        match = re.search(r"\btask\s*([12])\b", candidates, flags=re.IGNORECASE)
        if not match:
            return None
        return "Task 1" if match.group(1) == "1" else "Task 2"

    for e in entries:
        if not isinstance(e, dict) or e.get("skill") not in ("reading", "listening", "writing", "speaking"):
            skipped += 1
            continue
        rec_id = e.get("id") or f"v3-{uuid.uuid4()}"
        if rec_id in existing_ids:
            skipped += 1
            continue
        skill = e["skill"]
        band_val = None
        try:
            if e.get("band") not in ("", None):
                band_val = float(e["band"])
        except (TypeError, ValueError):
            band_val = None
        dur_sec = None
        try:
            if e.get("duration") not in ("", None):
                dur_sec = int(float(e["duration"]) * 60)
        except (TypeError, ValueError):
            dur_sec = None

        c_scores = []
        issues = []
        raw_c = e.get("criteria") or []
        if skill == "writing":
            task_type = infer_writing_task_type(e)
            codes = (["TA", "CC", "LR", "GRA"] if task_type == "Task 1"
                     else ["TR", "CC", "LR", "GRA"] if task_type == "Task 2"
                     else [None, "CC", "LR", "GRA"])
        else:
            task_type = None
            codes = criteria_map_by_skill.get(skill, [])

        for i, code in enumerate(codes):
            if i < len(raw_c) and raw_c[i] not in ("", None):
                try:
                    score_value = float(raw_c[i])
                    if code is None:
                        # Preserve the ambiguous first Writing score as an
                        # explicit migration issue rather than mislabel TA as TR.
                        issues.append({
                            "category": "Legacy Writing criterion ambiguous (TR/TA)",
                            "severity": "medium",
                            "evidence_summary": (
                                f"v3 stored first Writing criterion as TR / TA with score {score_value:g}, "
                                "but this record does not explicitly identify Task 1 or Task 2. "
                                "Score preserved here; criterion code intentionally not assigned."
                            ),
                            "source_type": "teacher",
                        })
                    else:
                        c_scores.append({
                            "criterion_code": code,
                            "score": score_value,
                            "score_source": "teacher",
                            "evidence_note": f"Migrated from v3; inferred {task_type}" if skill == "writing" else "Migrated from v3",
                        })
                except (TypeError, ValueError):
                    pass

        for tag in (e.get("weaknessTags") or []):
            issues.append({
                "category": str(tag),
                "severity": "medium",
                "evidence_summary": f"Migrated tag from v3 record: {e.get('label') or e.get('fileName') or 'Untitled'}",
                "source_type": "teacher",
            })
        if e.get("weaknessNote"):
            issues.append({
                "category": "General note (migrated)",
                "severity": "low",
                "evidence_summary": str(e["weaknessNote"])[:400],
                "source_type": "teacher",
            })

        save_test_record({
            "id": rec_id,
            "skill": skill,
            "source_platform": e.get("source") or "Legacy v3",
            "test_name": e.get("label") or e.get("fileName") or "Migrated v3 Entry",
            "task_type": task_type if skill == "writing" else e.get("task_type"),
            "test_date": e.get("date") or _now_iso()[:10],
            "duration_seconds": dur_sec,
            "reported_band": band_val,
            "band_source": "teacher" if skill in ("writing", "speaking") and band_val is not None else "platform",
            "extraction_engine": "v3_migration",
            "extraction_confidence": "medium",
            "needs_verification": False,
            "file_name": e.get("fileName"),
            "criterion_scores": c_scores,
            "feedback_issues": issues,
            "questions": [],
        }, db_path)
        imported += 1

    return {"imported": imported, "skipped": skipped}
