"""Regression tests for safe migration of legacy v3 localStorage entries."""
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.services.db import get_test_detail, init_db, migrate_v3_entries


def main() -> int:
    checks = {}
    entries = [
        {"id": "legacy-task1", "skill": "writing", "label": "IELTS Writing Task 1",
         "date": "2026-12-01", "criteria": ["6", "6.5", "7", "6.5"]},
        {"id": "legacy-task2", "skill": "writing", "label": "IELTS Writing Task 2",
         "date": "2026-12-02", "criteria": ["7", "7", "7", "7"]},
        {"id": "legacy-ambiguous", "skill": "writing", "label": "Writing practice",
         "date": "2026-12-03", "criteria": ["5.5", "6", "6.5", "6"]},
    ]
    with TemporaryDirectory() as td:
        db = Path(td) / "migration.sqlite"
        init_db(db)
        result = migrate_v3_entries(entries, db)
        task1 = get_test_detail("legacy-task1", db)
        task2 = get_test_detail("legacy-task2", db)
        ambiguous = get_test_detail("legacy-ambiguous", db)
        task1_scores = {x["criterion_code"]: x["score"] for x in task1["criterion_scores"]}
        task2_scores = {x["criterion_code"]: x["score"] for x in task2["criterion_scores"]}
        ambiguous_scores = {x["criterion_code"]: x["score"] for x in ambiguous["criterion_scores"]}
        ambiguous_notes = ambiguous["feedback_issues"]
        checks["task1_first_score_mapped_to_TA"] = task1_scores.get("TA") == 6.0 and "TR" not in task1_scores
        checks["task2_first_score_mapped_to_TR"] = task2_scores.get("TR") == 7.0 and "TA" not in task2_scores
        checks["ambiguous_first_score_not_mislabelled"] = "TR" not in ambiguous_scores and "TA" not in ambiguous_scores
        checks["ambiguous_first_score_preserved_in_note"] = any("score 5.5" in x["evidence_summary"] for x in ambiguous_notes)
        checks["other_criteria_preserved"] = ambiguous_scores == {"CC": 6.0, "LR": 6.5, "GRA": 6.0}
        checks["all_entries_imported"] = result == {"imported": 3, "skipped": 0}
    for name, passed in checks.items():
        print(f"{'PASS' if passed else 'FAIL'}: {name}")
    print(f"Summary: {sum(checks.values())}/{len(checks)} checks passed")
    return 0 if all(checks.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
