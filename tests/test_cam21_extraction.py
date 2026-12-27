"""Regression test for the supplied Cambridge 21 Engnovate Reading export."""
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.services.extractor import extract_document_local


def main() -> int:
    if len(sys.argv) != 2:
        print("Usage: python tests/test_cam21_extraction.py <cambridge-reading.pdf>")
        return 2
    pdf_path = Path(sys.argv[1])
    if not pdf_path.is_file():
        print(f"PDF not found: {pdf_path}")
        return 2

    record = extract_document_local(pdf_path)
    checks = {
        "skill": record.get("skill") == "reading",
        "question_count": record.get("total_questions") == 40,
        "raw_correct": record.get("raw_correct") == 38,
        "reported_band": record.get("reported_band") == 8.5,
        "calculated_band": record.get("calculated_band") == 8.5,
        "q32_incorrect": next(q for q in record["questions"] if q["question_number"] == 32).get("is_correct") is False,
        "q38_incorrect": next(q for q in record["questions"] if q["question_number"] == 38).get("is_correct") is False,
        "no_speculative_error_cause": all(
            q.get("error_cause") == "Uncertain — insufficient evidence"
            and q.get("error_cause_confidence") == "uncertain"
            for q in record["questions"] if q.get("is_correct") is False
        ),
        "no_manual_review": record.get("needs_verification") is False,
    }
    for name, passed in checks.items():
        print(f"{'PASS' if passed else 'FAIL'}: {name}")
    print(f"Summary: {record.get('raw_correct')}/{record.get('total_questions')} | reported={record.get('reported_band')} | calculated={record.get('calculated_band')}")
    return 0 if all(checks.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
