"""Independent verification and cross-check engine for extracted IELTS records."""
import re
from typing import Any, Dict, List, Optional

from backend.services.schemas import (
    LISTENING_QUESTION_TYPES,
    READING_QUESTION_TYPES,
    estimate_band_from_raw,
)


def normalize_answer(val: Optional[str]) -> str:
    if val is None:
        return ""
    s = str(val).strip()
    # If formatted like "F. outdated methods" or "H. migrant workers", extract leading option letter for comparison
    m = re.match(r"^([A-Z])\.\s+.+$", s)
    if m:
        return m.group(1).upper()
    s = re.sub(r"\s+", " ", s)
    return s.strip(" .,:;").upper()


def answers_match(selected: Optional[str], correct: Optional[str]) -> Optional[bool]:
    if not selected or not correct:
        return None
    ns = normalize_answer(selected)
    nc = normalize_answer(correct)
    if not ns or not nc:
        return None
    # Support slash-separated acceptable alternatives in Answer Keys e.g. "WELLBEING / WELL-BEING"
    options = [opt.strip() for opt in nc.split("/") if opt.strip()]
    if ns in options:
        return True
    # Also allow letter match if one is "F" and other is "F. outdated methods"
    return ns == nc


def validate_and_reconcile(record: Dict[str, Any]) -> Dict[str, Any]:
    """
    Validates extracted answers against Answer Key and visual mark indicators.
    Never silently guesses missing or conflicting answers; marks them for review.
    """
    skill = record.get("skill", "reading")
    questions: List[Dict[str, Any]] = record.get("questions") or []
    flags: List[str] = []

    if skill in ("reading", "listening") and questions:
        # Sort and deduplicate by question_number
        seen = {}
        for q in questions:
            qn = int(q.get("question_number", 0))
            if qn <= 0:
                continue
            seen[qn] = q
        questions = [seen[k] for k in sorted(seen.keys())]

        valid_types = READING_QUESTION_TYPES if skill == "reading" else LISTENING_QUESTION_TYPES
        correct_count = 0
        incorrect_count = 0
        uncertain_count = 0

        for q in questions:
            sel = q.get("selected_answer")
            cor = q.get("correct_answer")
            mark = q.get("mark_detected")  # 'correct' | 'incorrect' | 'none' | None
            match_result = answers_match(sel, cor)

            notes = []
            if q.get("verification_note"):
                notes.append(str(q["verification_note"]))

            # Validate question_type taxonomy
            qt = q.get("question_type") or "Unknown"
            if qt not in valid_types:
                notes.append(f"Question type '{qt}' outside standard taxonomy; verify.")
                q["verification_status"] = "needs_review"

            # Engnovate exports a per-question green check / red cross. When present,
            # this visual result is the authoritative correctness signal. The selected
            # answer may be absent or mis-read in exported layouts (especially paired MCQ
            # and map-label tasks), so never let a guessed text answer override the mark.
            if mark in ("correct", "incorrect"):
                q["is_correct"] = (mark == "correct")
                q["verification_status"] = "verified"
                if sel is None or str(sel).strip() == "":
                    notes.append("Correctness read from the platform mark; selected answer is not visible in the PDF.")
                elif cor is not None and str(cor).strip() and match_result is not None and ((mark == "correct") != bool(match_result)):
                    # The visual mark is reliable for correctness, but a conflicting
                    # extracted string is likely neighboring layout text, not a response.
                    q["selected_answer"] = None
                    q["verification_status"] = "needs_review"
                    notes.append("Extracted answer text conflicts with the platform mark/key and was discarded rather than shown as a guessed response.")
            elif sel is None or str(sel).strip() == "":
                q["is_correct"] = None
                q["verification_status"] = "uncertain"
                notes.append("Missing selected answer and visual mark; verify manually.")
            elif cor is None or str(cor).strip() == "":
                q["is_correct"] = None
                q["verification_status"] = "uncertain"
                notes.append("Missing official Answer Key entry; verify correctness.")
            else:
                q["is_correct"] = bool(match_result)
                q["verification_status"] = "verified" if match_result is not None else "uncertain"

            # Assign error_category if incorrect and none set yet
            if q.get("is_correct") is False:
                incorrect_count += 1
                if not q.get("error_category"):
                    q["error_category"] = q.get("question_type") or "Uncategorized"
                if not q.get("error_cause"):
                    q["error_cause"] = "Uncertain — insufficient evidence"
                    q["error_cause_confidence"] = "uncertain"
            elif q.get("is_correct") is True:
                correct_count += 1
                q["error_category"] = None
                q["error_cause"] = None
            else:
                uncertain_count += 1

            if q.get("verification_status") != "verified":
                uncertain_count += 1 if q.get("is_correct") is not None else 0

            q["verification_note"] = " ".join(dict.fromkeys(notes)) if notes else None

        total = len(questions)
        if skill in ("reading", "listening") and total > 0:
            missing_nums = sorted(set(range(1, max(40, total) + 1)) - {q["question_number"] for q in questions})
            if missing_nums and total < 40:
                flags.append(f"Missing question numbers: {missing_nums[:15]}{'...' if len(missing_nums) > 15 else ''}")

        record["questions"] = questions
        record["raw_correct"] = correct_count
        record["total_questions"] = total

        est_band = estimate_band_from_raw(skill, correct_count, total)
        record["calculated_band"] = est_band

        reported = record.get("reported_band")
        if reported is not None and est_band is not None and abs(float(reported) - float(est_band)) > 0.01:
            flags.append(
                f"Band mismatch: document reports {reported}, while {correct_count}/{total} maps to {est_band} on standard reference table."
            )
        if reported is None and est_band is not None:
            record["reported_band"] = est_band
            record["band_source"] = "calculated"

        flagged_qs = [q["question_number"] for q in questions if q.get("verification_status") != "verified"]
        if flagged_qs:
            flags.append(f"{len(flagged_qs)} question(s) flagged for manual review: Q{', Q'.join(map(str, flagged_qs[:20]))}.")

        record["needs_verification"] = bool(flags) or record.get("extraction_confidence") == "low"
        record["verification_summary"] = " | ".join(flags) if flags else "All extracted items cross-checked cleanly against Answer Key and marks."

    elif skill == "writing":
        # Protect: ensure criteria distinguish Task 1 (TA) vs Task 2 (TR)
        task = (record.get("task_type") or "").lower()
        for cs in record.get("criterion_scores") or []:
            if "task 1" in task and cs["criterion_code"] == "TR":
                cs["criterion_code"] = "TA"
            elif "task 2" in task and cs["criterion_code"] == "TA":
                cs["criterion_code"] = "TR"
        if not record.get("criterion_scores"):
            flags.append("No criterion scores extracted; please review or enter teacher/AI scores.")
        record["needs_verification"] = bool(flags) or record.get("extraction_confidence") == "low"
        record["verification_summary"] = " | ".join(flags) if flags else "Writing assessment verified."

    elif skill == "speaking":
        # Never claim to evaluate pronunciation accurately from text transcripts alone
        if not record.get("pronunciation_evaluable", False):
            record["criterion_scores"] = [
                cs for cs in (record.get("criterion_scores") or [])
                if not (cs["criterion_code"] == "PR" and cs.get("score_source") == "ai_estimate")
            ]
            flags.append("Pronunciation cannot be accurately estimated from text alone; only teacher-assigned PR scores are kept.")
        record["needs_verification"] = bool(flags) or record.get("extraction_confidence") == "low"
        record["verification_summary"] = " | ".join(flags) if flags else "Speaking assessment verified."

    return record
