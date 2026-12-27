"""Smoke/regression tests for SQLite persistence and backup integrity."""
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.services.db import (
    export_full_backup,
    get_conn,
    get_test_detail,
    import_backup,
    init_db,
    log_upload,
    replace_analytics_cache,
    save_test_record,
)


def main() -> int:
    checks = {}
    with TemporaryDirectory() as td:
        source_db = Path(td) / "source.sqlite"
        restored_db = Path(td) / "restored.sqlite"
        init_db(source_db)
        init_db(restored_db)

        teacher_record = {
            "id": "teacher-score-test", "skill": "writing", "test_name": "Task 1",
            "test_date": "2026-12-21", "task_type": "Task 1", "reported_band": 6.5,
            "band_source": "teacher",
            "criterion_scores": [
                {"criterion_code": "TA", "score": 6.0, "score_source": "teacher"},
                {"criterion_code": "CC", "score": 6.5, "score_source": "teacher"},
            ],
        }
        save_test_record(teacher_record, source_db)
        ai_update = {
            "id": "teacher-score-test", "skill": "writing", "test_name": "Task 1 updated",
            "test_date": "2026-12-21", "task_type": "Task 1", "reported_band": 8.0,
            "band_source": "ai_estimate",
            "criterion_scores": [
                {"criterion_code": "TA", "score": 8.0, "score_source": "ai_estimate"},
                {"criterion_code": "CC", "score": 8.0, "score_source": "ai_estimate"},
                {"criterion_code": "LR", "score": 7.0, "score_source": "ai_estimate"},
            ],
        }
        detail = save_test_record(ai_update, source_db)
        scores = {x["criterion_code"]: (x["score"], x["score_source"]) for x in detail["criterion_scores"]}
        checks["teacher_overall_band_protected"] = detail["reported_band"] == 6.5 and detail["band_source"] == "teacher"
        checks["teacher_criteria_protected"] = scores.get("TA") == (6.0, "teacher") and scores.get("CC") == (6.5, "teacher")
        checks["no_duplicate_teacher_criteria"] = len([x for x in detail["criterion_scores"] if x["criterion_code"] == "TA"]) == 1
        checks["new_ai_criterion_saved"] = scores.get("LR") == (7.0, "ai_estimate")

        log_upload("sample.pdf", "abc123", "application/pdf", 1234, False, "local", "success", db_path=source_db)
        replace_analytics_cache(
            [{"skill": "reading", "category": "Matching Headings", "occurrences": 2,
              "total_attempts": 4, "error_rate": 0.5, "trend_status": "stable", "tests": ["t1"], "dates": ["2026-12-21"]}],
            [{"priority_rank": 1, "skill": "reading", "target_area": "Matching Headings",
              "reason": "Repeated errors", "evidence": ["t1"], "exercise": "Practice one passage",
              "evaluation_metric": "Accuracy"}],
            source_db,
        )
        backup = export_full_backup(source_db)
        checks["backup_contains_analytics"] = bool(backup.get("weakness_patterns")) and bool(backup.get("recommendations"))
        checks["backup_contains_upload_audit"] = len(backup.get("upload_audit_log", [])) == 1
        result = import_backup(backup, restored_db)
        restored = get_test_detail("teacher-score-test", restored_db)
        with get_conn(restored_db) as conn:
            audit_count = conn.execute("SELECT COUNT(*) FROM upload_audit_log").fetchone()[0]
            wp_count = conn.execute("SELECT COUNT(*) FROM weakness_patterns").fetchone()[0]
            rec_count = conn.execute("SELECT COUNT(*) FROM recommendations").fetchone()[0]
        checks["backup_test_restored"] = result["imported"] == 1 and restored is not None
        checks["backup_audit_restored"] = audit_count == 1
        checks["backup_analytics_restored"] = wp_count == 1 and rec_count == 1

    for name, passed in checks.items():
        print(f"{'PASS' if passed else 'FAIL'}: {name}")
    print(f"Summary: {sum(checks.values())}/{len(checks)} checks passed")
    return 0 if all(checks.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
