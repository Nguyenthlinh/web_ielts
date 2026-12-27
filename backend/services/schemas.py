"""Canonical IELTS Progress Hub v4 taxonomies, band tables, and structured JSON schemas."""

READING_QUESTION_TYPES = [
    "True / False / Not Given",
    "Yes / No / Not Given",
    "Matching Headings",
    "Matching Information",
    "Matching Features",
    "Matching Sentence Endings",
    "Multiple Choice",
    "Sentence Completion",
    "Summary Completion",
    "Note Completion",
    "Table Completion",
    "Flow-chart Completion",
    "Short Answer Questions",
    "Diagram Labelling",
]

LISTENING_QUESTION_TYPES = [
    "Multiple Choice",
    "Matching",
    "Map / Plan / Diagram Labelling",
    "Form Completion",
    "Note Completion",
    "Table Completion",
    "Flow-chart Completion",
    "Sentence Completion",
    "Short Answer Questions",
]

READING_ERROR_CAUSES = [
    "Misunderstanding paraphrases",
    "Confusing specific details with main idea",
    "Misinterpreting True / False / Not Given",
    "Misinterpreting Yes / No / Not Given",
    "Keyword matching instead of meaning",
    "Failing to identify relevant paragraph",
    "Vocabulary misunderstanding",
    "Incorrect interpretation of sentence relationships",
    "Word-limit or copying error",
    "Uncertain — insufficient evidence",
]

LISTENING_ERROR_CATEGORIES = [
    "Spelling error",
    "Singular / plural error",
    "Word-limit violation",
    "Number or date error",
    "Distractor-related mistake",
    "Failure to recognize paraphrases",
    "Missing information (comprehension)",
    "Pronunciation / connected speech misunderstanding",
    "Uncertain — insufficient evidence",
]

WRITING_CRITERIA_TASK1 = ["TA", "CC", "LR", "GRA"]
WRITING_CRITERIA_TASK2 = ["TR", "CC", "LR", "GRA"]
SPEAKING_CRITERIA = ["FC", "LR", "GRA", "PR"]

CRITERIA_LABELS = {
    "TA": "Task Achievement",
    "TR": "Task Response",
    "CC": "Coherence and Cohesion",
    "LR": "Lexical Resource",
    "GRA": "Grammatical Range and Accuracy",
    "FC": "Fluency and Coherence",
    "PR": "Pronunciation",
}

WRITING_ISSUE_CATEGORIES = [
    "Insufficient task coverage",
    "Weak idea development",
    "Unclear paragraph organization",
    "Inappropriate vocabulary",
    "Repeated vocabulary",
    "Incorrect collocations",
    "Grammatical errors",
    "Inaccurate paraphrasing",
    "Weak overview or key-feature selection",
    "Cohesion / linking overuse",
]

SPEAKING_ISSUE_CATEGORIES = [
    "Hesitation and long pauses",
    "Repetition",
    "Limited vocabulary",
    "Inappropriate collocations",
    "Underdeveloped answers",
    "Grammatical inaccuracies",
    "Pronunciation and word stress",
    "Weak coherence",
    "Difficulty developing abstract ideas (Part 3)",
]

# Standard Academic Reading raw-to-band reference table (approximate; flagged if platform differs)
ACADEMIC_READING_BAND_TABLE = [
    (39, 40, 9.0),
    (37, 38, 8.5),
    (35, 36, 8.0),
    (33, 34, 7.5),
    (30, 32, 7.0),
    (27, 29, 6.5),
    (23, 26, 6.0),
    (19, 22, 5.5),
    (15, 18, 5.0),
    (13, 14, 4.5),
    (10, 12, 4.0),
    (8, 9, 3.5),
    (6, 7, 3.0),
    (4, 5, 2.5),
]

LISTENING_BAND_TABLE = [
    (39, 40, 9.0),
    (37, 38, 8.5),
    (35, 36, 8.0),
    (32, 34, 7.5),
    (30, 31, 7.0),
    (26, 29, 6.5),
    (23, 25, 6.0),
    (18, 22, 5.5),
    (16, 17, 5.0),
    (13, 15, 4.5),
    (11, 12, 4.0),
    (8, 10, 3.5),
    (6, 7, 3.0),
    (4, 5, 2.5),
]

def estimate_band_from_raw(skill: str, raw_correct: int, total: int = 40):
    if total != 40 or raw_correct is None:
        return None
    table = ACADEMIC_READING_BAND_TABLE if skill == "reading" else LISTENING_BAND_TABLE if skill == "listening" else None
    if not table:
        return None
    for lo, hi, band in table:
        if lo <= raw_correct <= hi:
            return band
    return 2.0 if raw_correct > 0 else 0.0

# JSON Schema handed to Gemini / OpenAI Structured Outputs
ANALYSIS_OUTPUT_JSON_SCHEMA = {
    "type": "object",
    "required": ["skill", "test_name", "source_platform", "extraction_confidence", "questions"],
    "properties": {
        "skill": {"type": "string", "enum": ["reading", "listening", "writing", "speaking"]},
        "source_platform": {"type": "string"},
        "test_name": {"type": "string"},
        "test_date": {"type": ["string", "null"], "description": "YYYY-MM-DD if determinable"},
        "duration_seconds": {"type": ["integer", "null"]},
        "reported_band": {"type": ["number", "null"]},
        "band_source": {"type": "string", "enum": ["platform", "teacher", "ai_estimate", "calculated", "unknown"]},
        "task_type": {"type": ["string", "null"], "description": "Task 1, Task 2, Part 1, Part 2, Part 3, Full Mock, etc."},
        "course_material": {"type": ["string", "null"]},
        "topic": {"type": ["string", "null"]},
        "extraction_confidence": {"type": "string", "enum": ["high", "medium", "low"]},
        "notes": {"type": "string"},
        "pronunciation_evaluable": {"type": "boolean"},
        "questions": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["question_number", "passage_or_section", "question_type", "selected_answer", "correct_answer", "is_correct", "verification_status"],
                "properties": {
                    "question_number": {"type": "integer"},
                    "passage_or_section": {"type": "integer"},
                    "question_type": {"type": "string"},
                    "question_subtype": {"type": ["string", "null"]},
                    "selected_answer": {"type": ["string", "null"]},
                    "correct_answer": {"type": ["string", "null"]},
                    "is_correct": {"type": ["boolean", "null"]},
                    "mark_detected": {"type": ["string", "null"], "enum": ["correct", "incorrect", "none", None]},
                    "error_category": {"type": ["string", "null"]},
                    "error_cause": {"type": ["string", "null"]},
                    "error_cause_confidence": {"type": "string", "enum": ["high", "medium", "low", "uncertain"]},
                    "verification_status": {"type": "string", "enum": ["verified", "needs_review", "uncertain"]},
                    "verification_note": {"type": ["string", "null"]}
                }
            }
        },
        "criterion_scores": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["criterion_code", "score", "score_source"],
                "properties": {
                    "criterion_code": {"type": "string", "enum": ["TA", "TR", "CC", "LR", "GRA", "FC", "PR"]},
                    "score": {"type": "number"},
                    "score_source": {"type": "string", "enum": ["teacher", "ai_estimate"]},
                    "evidence_note": {"type": ["string", "null"]}
                }
            }
        },
        "feedback_issues": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["category", "evidence_summary", "source_type"],
                "properties": {
                    "category": {"type": "string"},
                    "severity": {"type": "string", "enum": ["high", "medium", "low"]},
                    "evidence_summary": {"type": "string"},
                    "targeted_exercise": {"type": ["string", "null"]},
                    "source_type": {"type": "string", "enum": ["teacher", "ai_analysis"]},
                    "part_or_task": {"type": ["string", "null"]}
                }
            }
        }
    }
}
