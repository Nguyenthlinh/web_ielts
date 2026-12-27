"""General multi-format IELTS document extractor (PDF layout+vector, DOCX, TXT).

IMPORTANT: Contains NO hardcoded test answers or test-specific rules.
Works dynamically across Engnovate, IELTS Mate, TrueIELTS, and teacher feedback files.
"""
import hashlib
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import pdfplumber
import pypdf
from docx import Document

from backend.services.schemas import (
    CRITERIA_LABELS,
    LISTENING_QUESTION_TYPES,
    READING_QUESTION_TYPES,
    SPEAKING_ISSUE_CATEGORIES,
    WRITING_ISSUE_CATEGORIES,
)
from backend.services.validator import answers_match, validate_and_reconcile


def compute_sha256(file_path: Path) -> str:
    h = hashlib.sha256()
    with open(file_path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def extract_raw_document(file_path: Path) -> Dict[str, Any]:
    """Reads text and detects whether a PDF is scanned/image-only."""
    suffix = file_path.suffix.lower()
    if suffix == ".txt":
        raw = file_path.read_bytes()
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            text = raw.decode("latin-1", errors="replace")
        return {"file_type": "txt", "full_text": text, "pages_text": [text], "num_pages": 1, "is_scanned": False, "metadata": {}}

    if suffix == ".docx":
        doc = Document(str(file_path))
        parts = [p.text.strip() for p in doc.paragraphs if p.text.strip()]
        for table in doc.tables:
            for row in table.rows:
                cells = [c.text.strip().replace("\n", " ") for c in row.cells]
                if any(cells):
                    parts.append(" | ".join(cells))
        text = "\n".join(parts)
        return {"file_type": "docx", "full_text": text, "pages_text": [text], "num_pages": 1, "is_scanned": False, "metadata": {}}

    if suffix == ".pdf":
        reader = pypdf.PdfReader(str(file_path))
        pages_text = [(p.extract_text() or "") for p in reader.pages]
        full_text = "\n".join(pages_text)
        avg_chars = (len(full_text.strip()) / len(pages_text)) if pages_text else 0
        is_scanned = avg_chars < 120
        meta = {k: str(v) for k, v in (reader.metadata or {}).items()}
        return {
            "file_type": "pdf",
            "full_text": full_text,
            "pages_text": pages_text,
            "num_pages": len(pages_text),
            "is_scanned": is_scanned,
            "metadata": meta,
        }

    raise ValueError(f"Unsupported file format: {suffix}")


# ---------------------------------------------------------------------------
# General Metadata & Taxonomy Classifiers
# ---------------------------------------------------------------------------

def detect_source_platform(full_text: str, file_name: str, metadata: Dict[str, str]) -> str:
    combined = f"{full_text[:3000]} {full_text[-3000:]} {file_name} {metadata}".lower()
    if "engnovate" in combined:
        return "Engnovate"
    if "ieltsmate" in combined or "ielts mate" in combined:
        return "IELTS Mate"
    if "trueielts" in combined or "true ielts" in combined:
        return "TrueIELTS"
    if "cambridge" in combined and "teacher" in combined:
        return "Teacher Assessment"
    if re.search(r"teacher|examiner|instructor|tutor|mentor|marked by", combined):
        return "Teacher Assessment"
    return "Uploaded File"


def detect_skill(full_text: str, file_name: str, metadata: Dict[str, str]) -> str:
    head = f"{metadata.get('/Title', '')} {file_name} {full_text[:2500]}".lower()
    if re.search(r"\bielts\b.*\breading\b|reading passage\s*1|reading test", head):
        return "reading"
    if re.search(r"\bielts\b.*\blistening\b|section\s*1.*audio|listening test", head):
        return "listening"
    if re.search(r"\bwriting\b|task achievement|task response|writing task\s*[12]|essay feedback", head):
        return "writing"
    if re.search(r"\bspeaking\b|fluency and coherence|pronunciation|cue card|part\s*[123]\s*speaking", head):
        return "speaking"
    # Broad fallback count
    scores = {
        "reading": len(re.findall(r"passage\s*[123]|true\s*/?\s*false\s*/?\s*not given|matching headings", full_text.lower())),
        "listening": len(re.findall(r"section\s*[1-4]|form completion|map labelling|audio", full_text.lower())),
        "writing": len(re.findall(r"task response|task achievement|coherence and cohesion|grammatical range", full_text.lower())),
        "speaking": len(re.findall(r"fluency|pronunciation|cue card|hesitation", full_text.lower())),
    }
    best = max(scores, key=scores.get)
    return best if scores[best] > 0 else "reading"


def detect_test_name(full_text: str, file_name: str, metadata: Dict[str, str]) -> str:
    title = (metadata.get("/Title") or "").strip()
    if title:
        # Remove common site suffixes like "(Free Online Test & Instant Scoring)"
        cleaned = re.sub(r"\s*\([^)]*(?:free|online|scoring|instant)[^)]*\)", "", title, flags=re.I).strip()
        if len(cleaned) >= 5:
            return cleaned
    for line in full_text.splitlines()[:15]:
        line = line.strip()
        if re.search(r"cambridge|ielts|test\s*\d+|vol\s*\d+|forecast", line, re.I) and 6 <= len(line) <= 90:
            cleaned = re.sub(r"\s*\([^)]*(?:free|online|scoring|instant)[^)]*\)", "", line, flags=re.I).strip()
            return cleaned
    return Path(file_name).stem.replace("_", " ").replace("-", " ").strip() or "Untitled Test"


def detect_test_date(full_text: str, file_name: str, metadata: Dict[str, str]) -> str:
    # 1. Check DD/MM/YY or DD/MM/YYYY header timestamp
    m = re.search(r"\b(\d{1,2})/(\d{1,2})/(\d{2,4})\b", full_text[:400])
    if m:
        d, mo, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if y < 100:
            y += 2000
        if 1 <= mo <= 12 and 1 <= d <= 31:
            return f"{y:04d}-{mo:02d}-{d:02d}"
    # 2. ISO YYYY-MM-DD anywhere in header
    m = re.search(r"\b(20\d{2})-(\d{2})-(\d{2})\b", full_text[:600])
    if m:
        return m.group(0)
    # 3. PDF CreationDate (e.g. D:20261221062301+00'00')
    cd = metadata.get("/CreationDate", "")
    m = re.search(r"D:(\d{4})(\d{2})(\d{2})", cd)
    if m:
        return f"{m.group(1)}-{m.group(2)}-{m.group(3)}"
    # 4. Date inside filename like (21-12) or 2026-12-21
    m = re.search(r"\b(20\d{2})[-_](\d{2})[-_](\d{2})\b", file_name)
    if m:
        return f"{m.group(1)}-{m.group(2)}-{m.group(3)}"
    return datetime.now().strftime("%Y-%m-%d")


def detect_duration_seconds(full_text: str) -> Optional[int]:
    head = full_text[:1000]
    m = re.search(r"\b(\d{1,2}):(\d{2}):(\d{2})\b", head)
    if m:
        h, mi, s = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if h <= 3 and mi < 60 and s < 60:
            return h * 3600 + mi * 60 + s
    m = re.search(r"(?:duration|time(?:\s*taken)?)[^\d]{0,12}(\d{1,3})\s*(?:min|minutes)", head, re.I)
    if m:
        return int(m.group(1)) * 60
    return None


def detect_reported_band(full_text: str) -> Optional[float]:
    m = re.search(
        r"(?:band\s*score|overall\s*band|estimated\s*band|final\s*band|overall\s*score)[^\d]{0,15}([0-9](?:[.,][05])?)\b",
        full_text[:3000],
        re.I,
    )
    if m:
        val = float(m.group(1).replace(",", "."))
        if 0.0 <= val <= 9.0:
            return val
    return None


def classify_question_block(instruction_text: str, skill: str = "reading") -> Tuple[str, Optional[str]]:
    """Classifies question type strictly from instruction heading text (no test-specific logic)."""
    t = re.sub(r"\s+", " ", instruction_text).lower()
    if skill == "listening":
        if "map" in t or "plan" in t or "diagram" in t or "label the" in t:
            return "Map / Plan / Diagram Labelling", None
        if "complete the form" in t:
            return "Form Completion", None
        if "complete the note" in t:
            return "Note Completion", None
        if "complete the table" in t:
            return "Table Completion", None
        if "flow-chart" in t or "flowchart" in t:
            return "Flow-chart Completion", None
        if "complete the sentence" in t:
            return "Sentence Completion", None
        if "short answer" in t or "answer the questions below" in t:
            return "Short Answer Questions", None
        if "match" in t or "which " in t and "list of" in t:
            return "Matching", None
        if "choose the correct letter" in t or "choose two letters" in t:
            return "Multiple Choice", None
        return "Short Answer Questions", None

    # Reading 14-type official taxonomy
    if re.search(r"\btrue\b.*\bfalse\b.*\bnot given\b", t):
        return "True / False / Not Given", None
    if re.search(r"\byes\b.*\bno\b.*\bnot given\b", t):
        return "Yes / No / Not Given", None
    if re.search(r"correct heading|list of headings|choose the heading", t):
        return "Matching Headings", None
    if re.search(r"which (?:section|paragraph) contains|which paragraph mentions", t):
        return "Matching Information", None
    if re.search(r"complete each sentence with the correct ending", t):
        return "Matching Sentence Endings", None
    if re.search(r"match each .* with the correct|list of (?:people|researchers|names|features|dates|places|countries|theories)", t):
        return "Matching Features", None
    if re.search(r"label the diagram|diagram below", t):
        return "Diagram Labelling", None
    if re.search(r"flow[- ]?chart", t):
        return "Flow-chart Completion", None
    if re.search(r"complete the table", t):
        return "Table Completion", None
    if re.search(r"complete the summary", t):
        if re.search(r"list of words|box below|from the list|a-[a-z]", t):
            return "Summary Completion", "word list"
        return "Summary Completion", "from passage"
    if re.search(r"complete the notes", t):
        return "Note Completion", None
    if re.search(r"complete the sentences", t):
        return "Sentence Completion", None
    if re.search(r"choose the correct letter|choose two letters|choose three letters", t):
        return "Multiple Choice", None
    if re.search(r"answer the questions below|no more than .* words", t):
        return "Short Answer Questions", None
    return "Multiple Choice", None


def infer_error_cause_from_evidence(question_type: str, selected: Optional[str], correct: Optional[str], explanation: str = "") -> Tuple[str, str]:
    """Do not infer a learner's reasoning from an incorrect answer alone.

    Question type, selected answer, correct answer, and answer-key explanation
    can establish what was wrong, but they do not establish why the learner
    chose it. Root-cause analysis requires learner/teacher evidence.
    """
    return ("Uncertain — insufficient evidence", "uncertain")


# ---------------------------------------------------------------------------
# PDF Answer Key Parser
# ---------------------------------------------------------------------------

def parse_answer_key_from_pdf(pdf: pdfplumber.PDF) -> Dict[int, Dict[str, str]]:
    """Extracts official Answer Key (# | Answer | Explanation) across trailing PDF pages."""
    answer_key: Dict[int, Dict[str, str]] = {}
    in_key = False
    for page in pdf.pages:
        txt = page.extract_text() or ""
        if re.search(r"^\s*Answer\s+Key\b", txt, re.I | re.M):
            in_key = True
        if not in_key:
            continue

        # 1. Try table extraction first (most accurate for Engnovate / printed HTML tables)
        tables = page.extract_tables() or []
        found_in_tables = False
        for tbl in tables:
            for row in tbl:
                if not row or len(row) < 2:
                    continue
                c0 = (row[0] or "").strip()
                if not re.match(r"^\d{1,2}$", c0):
                    continue
                qn = int(c0)
                if 1 <= qn <= 40:
                    ans = re.sub(r"\s+", " ", (row[1] or "").strip())
                    expl = re.sub(r"\s+", " ", (row[2] or "").strip()) if len(row) >= 3 else ""
                    if ans:
                        answer_key[qn] = {"answer": ans, "explanation": expl}
                        found_in_tables = True

        # 2. Fallback: line-by-line regex parser if pdfplumber table grid borders weren't detected
        if not found_in_tables:
            lines = [ln.strip() for ln in txt.splitlines() if ln.strip()]
            cur_q = None
            for ln in lines:
                if re.match(r"^#\s+Answer\s+Explanation$", ln, re.I) or ln.startswith("http"):
                    continue
                m = re.match(r"""^(\d{1,2})\s+([A-Za-z0-9][A-Za-z0-9\s\-/]{0,28}?)\s+([A-Z‘'"“].+)$""", ln)
                m_ng = re.match(r"^(\d{1,2})\s+(NOT\s+GIVEN|TRUE|FALSE|YES|NO)\s*(.*)$", ln, re.I)
                if m_ng:
                    qn = int(m_ng.group(1))
                    if 1 <= qn <= 40:
                        cur_q = qn
                        answer_key[qn] = {"answer": m_ng.group(2).upper(), "explanation": m_ng.group(3).strip()}
                elif m:
                    qn = int(m.group(1))
                    if 1 <= qn <= 40 and len(m.group(2).split()) <= 4:
                        cur_q = qn
                        answer_key[qn] = {"answer": m.group(2).strip(), "explanation": m.group(3).strip()}
                elif cur_q is not None and not re.match(r"^\d{1,2}/\d{1,2}/\d{2,4}|^\d+/\d+$", ln):
                    answer_key[cur_q]["explanation"] += " " + ln
    return answer_key


# ---------------------------------------------------------------------------
# PDF Coordinate-Aware Block & Vector Radio-Button Extractor
# ---------------------------------------------------------------------------

def _is_dark_dot(curve: Dict[str, Any]) -> bool:
    if not curve.get("fill"):
        return False
    w = curve["x1"] - curve["x0"]
    h = curve["bottom"] - curve["top"]
    if not (5.0 <= w <= 12.5 and 5.0 <= h <= 12.5):
        return False
    col = curve.get("non_stroking_color")
    if isinstance(col, (tuple, list)) and len(col) == 3:
        return max(col) < 0.45
    if isinstance(col, (tuple, list)) and len(col) == 1:
        return col[0] < 0.45
    return False


def _is_green(color) -> bool:
    if isinstance(color, (tuple, list)) and len(color) == 3:
        return color[1] > 0.35 and color[0] < 0.25 and color[2] < 0.25
    return False


def _is_red(color) -> bool:
    if isinstance(color, (tuple, list)) and len(color) == 3:
        return color[0] > 0.40 and color[1] < 0.25 and color[2] < 0.25
    return False


def _group_words_into_lines(words: List[Dict[str, Any]], y_tol: float = 4.0) -> List[Dict[str, Any]]:
    sorted_w = sorted(words, key=lambda w: (w["top"], w["x0"]))
    lines: List[List[Dict[str, Any]]] = []
    for w in sorted_w:
        if not lines or abs(w["top"] - lines[-1][0]["top"]) > y_tol:
            lines.append([w])
        else:
            lines[-1].append(w)
    out = []
    for ln in lines:
        ln_sorted = sorted(ln, key=lambda w: w["x0"])
        out.append({
            "top": sum(w["top"] for w in ln_sorted) / len(ln_sorted),
            "bottom": max(w["bottom"] for w in ln_sorted),
            "words": ln_sorted,
            "text": " ".join(w["text"] for w in ln_sorted),
        })
    return out


def _detect_matrix_column_xs(page: pdfplumber.page.Page, words: List[Dict[str, Any]], dot_xs: List[float]) -> Dict[str, float]:
    """Detects x-coordinates for matrix radio-button columns (e.g. A B C D ... G)."""
    # 1. Explicit header row with >= 3 consecutive single letters aligned horizontally on the right half
    single_letters = [w for w in words if re.match(r"^[A-I]$", w["text"]) and w["x0"] > page.width * 0.48]
    rows: List[List[Dict[str, Any]]] = []
    for w in sorted(single_letters, key=lambda x: (x["top"], x["x0"])):
        if not rows or abs(w["top"] - rows[-1][0]["top"]) > 5.0:
            rows.append([w])
        else:
            rows[-1].append(w)
    for r in rows:
        letters = sorted(r, key=lambda x: x["x0"])
        names = [x["text"] for x in letters]
        if len(letters) >= 4 and names[:4] == ["A", "B", "C", "D"]:
            return {x["text"]: (x["x0"] + x["x1"]) / 2 for x in letters}

    # 2. Fallback: stroked circles (unselected radio buttons) aligned in a grid on the right half
    circles = [
        c for c in page.curves
        if (14.0 <= (c["x1"] - c["x0"]) <= 24.0) and (c["x0"] > page.width * 0.50)
    ]
    if circles:
        # Cluster x-centers
        xs = sorted((c["x0"] + c["x1"]) / 2 for c in circles)
        clusters: List[List[float]] = []
        for x in xs:
            if not clusters or abs(x - clusters[-1][-1]) > 8.0:
                clusters.append([x])
            else:
                clusters[-1].append(x)
        # Filter real columns (>= 2 occurrences)
        cols = [sum(cl) / len(cl) for cl in clusters if len(cl) >= 2]
        if 3 <= len(cols) <= 9:
            return {chr(ord("A") + i): col_x for i, col_x in enumerate(cols)}

    # 3. Last-resort fallback: grid spacing from dot rects/filled curves (e.g. A..D evenly spaced)
    stroked_small = [
        c for c in page.curves
        if c.get("stroke") and not c.get("fill") and (10.0 <= (c["x1"] - c["x0"]) <= 26.0) and c["x0"] > page.width * 0.50
    ]
    if stroked_small:
        xs = sorted((c["x0"] + c["x1"]) / 2 for c in stroked_small)
        clusters = []
        for x in xs:
            if not clusters or abs(x - clusters[-1][-1]) > 8.0:
                clusters.append([x])
            else:
                clusters[-1].append(x)
        cols = [sum(cl) / len(cl) for cl in clusters]
        if 3 <= len(cols) <= 9:
            return {chr(ord("A") + i): col_x for i, col_x in enumerate(cols)}
    return {}


def extract_reading_or_listening_from_pdf(file_path: Path, skill: str) -> Dict[str, Any]:
    """Coordinate-aware Reading/Listening PDF parser combining text layout, vector radio dots, and Answer Key."""
    raw_doc = extract_raw_document(file_path)
    if raw_doc["is_scanned"]:
        return {
            "skill": skill,
            "source_platform": detect_source_platform(raw_doc["full_text"], file_path.name, raw_doc["metadata"]),
            "test_name": detect_test_name(raw_doc["full_text"], file_path.name, raw_doc["metadata"]),
            "test_date": detect_test_date(raw_doc["full_text"], file_path.name, raw_doc["metadata"]),
            "duration_seconds": None,
            "reported_band": None,
            "band_source": "unknown",
            "extraction_engine": "local_layout_verifier",
            "extraction_confidence": "low",
            "is_scanned": True,
            "questions": [],
            "notes": "PDF appears to be scanned / image-based (<120 text chars/page). Configure a Vision AI API key in backend .env to analyze scanned documents automatically.",
        }

    with pdfplumber.open(str(file_path)) as pdf:
        answer_key = parse_answer_key_from_pdf(pdf)

        # Pass 1: Detect Passage/Section headings & Question-Type blocks ("Questions 1-7", etc.)
        q_meta: Dict[int, Dict[str, Any]] = {}
        current_part = 1
        in_answer_key = False
        in_questions_section = False

        # Store per-page structured lines so Pass 2 can inspect radio buttons + marks
        question_pages: List[Tuple[int, List[Dict[str, Any]]]] = []
        pending_block: Optional[Dict[str, Any]] = None

        for p_idx, page in enumerate(pdf.pages):
            txt = page.extract_text() or ""
            if re.search(r"^\s*Answer\s+Key\b", txt, re.I | re.M):
                in_answer_key = True
            if in_answer_key:
                continue

            words = page.extract_words(keep_blank_chars=False, use_text_flow=False)
            lines = _group_words_into_lines(words)

            # Determine if this page contains questions (vs pure reading passage)
            page_has_q_block = bool(re.search(r"PART\s*\d+\s*[—–-]?\s*QUESTIONS|Questions?\s+\d+\s*[-–]\s*\d+", txt, re.I))
            marks_on_page = [ch for ch in page.chars if ch["text"] in ("✓", "×", "✗", "✕")]
            if page_has_q_block or marks_on_page or in_questions_section:
                # Reset passage mode when a new "PASSAGE N" starts without questions header
                if re.search(r"^\s*PASSAGE\s+([123])\b", txt, re.I | re.M) and not re.search(r"PART\s*\d+\s*[—–-]?\s*QUESTIONS", txt, re.I):
                    m_p = re.search(r"^\s*PASSAGE\s+([123])\b", txt, re.I | re.M)
                    current_part = int(m_p.group(1))
                    in_questions_section = False
                    continue
                if re.search(r"^\s*SECTION\s+([1-4])\b", txt, re.I | re.M) and not re.search(r"PART\s*\d+\s*[—–-]?\s*QUESTIONS", txt, re.I):
                    m_s = re.search(r"^\s*SECTION\s+([1-4])\b", txt, re.I | re.M)
                    current_part = int(m_s.group(1))

                in_questions_section = True
                question_pages.append((p_idx, lines))

            # Track passage/part headers and question-range instructions
            for ln in lines:
                line_text = ln["text"].strip()
                m_part = re.search(r"\bPART\s+([1-4])\s*[—–-]?\s*QUESTIONS\b", line_text, re.I)
                if m_part:
                    current_part = int(m_part.group(1))
                    continue

                m_range = re.search(r"^Questions?\s+(\d{1,2})\s*[-–]\s*(\d{1,2})\b", line_text, re.I)
                if m_range:
                    if pending_block:
                        qtype, qsub = classify_question_block(pending_block["text"], skill)
                        for qn in range(pending_block["start"], pending_block["end"] + 1):
                            q_meta[qn] = {"passage": pending_block["part"], "type": qtype, "subtype": qsub}
                    pending_block = {
                        "start": int(m_range.group(1)),
                        "end": int(m_range.group(2)),
                        "part": current_part,
                        "text": line_text,
                        "lines_collected": 0,
                    }
                elif pending_block and pending_block["lines_collected"] < 14:
                    # Collect instruction lines until first question line or limit
                    pending_block["text"] += " " + line_text
                    pending_block["lines_collected"] += 1
                    # Also classify early whenever we have instruction text
                    qtype, qsub = classify_question_block(pending_block["text"], skill)
                    for qn in range(pending_block["start"], pending_block["end"] + 1):
                        q_meta[qn] = {"passage": pending_block["part"], "type": qtype, "subtype": qsub}

        if pending_block:
            qtype, qsub = classify_question_block(pending_block["text"], skill)
            for qn in range(pending_block["start"], pending_block["end"] + 1):
                q_meta[qn] = {"passage": pending_block["part"], "type": qtype, "subtype": qsub}

        # Pass 2: Extract marks (✓ / ×), inline fill answers, and vector radio-button dots per question page
        extracted_items: Dict[int, Dict[str, Any]] = {}

        for p_idx, lines in question_pages:
            page = pdf.pages[p_idx]
            words = page.extract_words(keep_blank_chars=False, use_text_flow=False)
            marks = [ch for ch in page.chars if ch["text"] in ("✓", "×", "✗", "✕")]
            dark_dots = [c for c in page.curves if _is_dark_dot(c)]

            # Identify candidate question-number badge words (1..40) on this page
            q_badges = []
            for w in words:
                if re.match(r"^\d{1,2}$", w["text"]):
                    val = int(w["text"])
                    if 1 <= val <= 40:
                        q_badges.append({"num": val, "x0": w["x0"], "x1": w["x1"], "top": w["top"], "bottom": w["bottom"]})

            # Pair each visual mark (✓ / ×) with its nearest left-hand question badge on the same horizontal band
            page_q_anchors: List[Dict[str, Any]] = []
            used_qnums = set()
            for mk in sorted(marks, key=lambda m: (m["top"], m["x0"])):
                mx, my = mk["x0"], (mk["top"] + mk["bottom"]) / 2
                col = mk.get("non_stroking_color")
                is_chk = mk["text"] == "✓" or _is_green(col)
                is_crs = mk["text"] in ("×", "✗", "✕") or _is_red(col)
                mark_state = "correct" if is_chk else ("incorrect" if is_crs else "none")

                # Find closest question badge strictly to the left of the mark on nearly the same baseline
                candidates = [
                    b for b in q_badges
                    if b["num"] not in used_qnums
                    and abs(((b["top"] + b["bottom"]) / 2) - my) < 9.0
                    and 0 < (mx - b["x1"]) < 38.0
                ]
                if not candidates:
                    # Fallback slightly wider vertically
                    candidates = [
                        b for b in q_badges
                        if b["num"] not in used_qnums
                        and abs(((b["top"] + b["bottom"]) / 2) - my) < 26.0
                        and -110 < (mx - b["x0"]) < 110.0
                    ]
                if not candidates:
                    continue
                best = min(candidates, key=lambda b: abs(((b["top"] + b["bottom"]) / 2) - my) + abs(mx - b["x1"]) * 0.5)
                used_qnums.add(best["num"])
                anchor = {
                    "qnum": best["num"],
                    "mark": mark_state,
                    "mx": mx,
                    "mx1": mk["x1"],
                    "my": my,
                    "bx0": best["x0"],
                    "top": best["top"],
                    "bottom": best["bottom"],
                }
                page_q_anchors.append(anchor)

            # Determine if this page has a matrix grid for matching questions (dots on right half)
            right_dots = [d for d in dark_dots if (d["x0"] + d["x1"]) / 2 > page.width * 0.50]
            col_xs = _detect_matrix_column_xs(page, words, [(d["x0"] + d["x1"]) / 2 for d in right_dots]) if right_dots else {}

            # Sort anchors by vertical position so we can bound each question's vertical band for radio buttons
            sorted_anchors = sorted(page_q_anchors, key=lambda a: (a["top"], a["bx0"]))

            # Extract selected answers for each anchored question
            for idx, anc in enumerate(sorted_anchors):
                qn = anc["qnum"]
                qt = q_meta.get(qn, {}).get("type", "Unknown")
                sel_ans: Optional[str] = None
                method = "none"

                # A. Check if there is a horizontal matrix dot in the right half aligned with this question row
                if col_xs and right_dots:
                    row_y_lo = anc["top"] - 12
                    row_y_hi = anc["bottom"] + 38
                    row_dots = [
                        d for d in right_dots
                        if row_y_lo <= ((d["top"] + d["bottom"]) / 2) <= row_y_hi
                    ]
                    if len(row_dots) == 1:
                        dx = (row_dots[0]["x0"] + row_dots[0]["x1"]) / 2
                        closest_col = min(col_xs.items(), key=lambda kv: abs(kv[1] - dx))
                        if abs(closest_col[1] - dx) < 18.0:
                            sel_ans = closest_col[0]
                            method = "matrix_dot"

                # B. Vertical radio-button list (MCQ, TFNG, YNNG) — left-half dark dot below the question
                if sel_ans is None:
                    next_y = None
                    for later in sorted_anchors[idx + 1:]:
                        if later["top"] > anc["bottom"] + 15:
                            next_y = later["top"] - 4
                            break
                    band_hi = next_y if next_y is not None else page.height - 40
                    q_dots = [
                        d for d in dark_dots
                        if ((d["x0"] + d["x1"]) / 2) < page.width * 0.45
                        and (anc["bottom"] + 4) <= ((d["top"] + d["bottom"]) / 2) <= band_hi
                    ]
                    if len(q_dots) == 1:
                        dy = (q_dots[0]["top"] + q_dots[0]["bottom"]) / 2
                        # Match vertically to nearest option label (A/B/C/D) on the left side
                        opt_words = [
                            w for w in words
                            if re.match(r"^[A-D]$", w["text"])
                            and w["x0"] < page.width * 0.25
                            and abs(((w["top"] + w["bottom"]) / 2) - dy) < 10.0
                        ]
                        if opt_words:
                            letter = opt_words[0]["text"].upper()
                            # Map A/B/C to TRUE/FALSE/NOT GIVEN or YES/NO/NOT GIVEN based on question type
                            if qt == "True / False / Not Given":
                                sel_ans = {"A": "TRUE", "B": "FALSE", "C": "NOT GIVEN"}.get(letter, letter)
                            elif qt == "Yes / No / Not Given":
                                sel_ans = {"A": "YES", "B": "NO", "C": "NOT GIVEN"}.get(letter, letter)
                            else:
                                sel_ans = letter
                            method = "radio_dot"

                # C. For word-list Summary Completion, the selected option letter is printed
                # immediately after the visual mark (sometimes merged into one PDF word,
                # e.g. "✓H."). Do not mistake the option's definition for the response.
                if sel_ans is None and qt == "Summary Completion":
                    option_words = [
                        w for w in words
                        if abs(((w["top"] + w["bottom"]) / 2) - anc["my"]) < 8.5
                        and anc["mx"] - 1.0 <= w["x0"] <= anc["mx1"] + 22.0
                    ]
                    for ow in sorted(option_words, key=lambda w: w["x0"]):
                        m_selected = re.match(r"^[✓×✗✕]?([A-I])\.", ow["text"].strip())
                        if m_selected:
                            sel_ans = m_selected.group(1).upper()
                            method = "marked_wordlist_option"
                            break

                # D. Inline fill-in-the-blank / summary / note completion answer right after the ✓/× mark
                if sel_ans is None:
                    # Collect words on the same horizontal band strictly to the right of the mark, stopping at "Answer:" or next badge
                    same_line = sorted(
                        [
                            w for w in words
                            if abs(((w["top"] + w["bottom"]) / 2) - anc["my"]) < 8.5
                            and w["x0"] > anc["mx1"] - 1.0
                        ],
                        key=lambda w: w["x0"],
                    )
                    captured = []
                    for w in same_line:
                        if re.match(r"^Answer:?$", w["text"], re.I):
                            break
                        if re.match(r"^\d{1,2}$", w["text"]) and w["x0"] - anc["mx1"] > 80:
                            break
                        captured.append(w["text"])
                        if len(captured) >= 6:
                            break
                    # Check if wrapped to next line (e.g. Engnovate wraps input box below Q number!)
                    if not captured:
                        next_line = sorted(
                            [
                                w for w in words
                                if 8.5 <= (((w["top"] + w["bottom"]) / 2) - anc["my"]) <= 28.0
                                and w["x0"] < page.width * 0.45
                            ],
                            key=lambda w: w["x0"],
                        )
                        for w in next_line:
                            if re.match(r"^Answer:?$", w["text"], re.I):
                                break
                            captured.append(w["text"])
                            if len(captured) >= 4:
                                break
                    raw_sel = " ".join(captured).strip(" .,_;:|")
                    # Strip leading word-list letter format like "F. outdated methods" -> "F" (and store note)
                    m_opt = re.match(r"^([A-I])\.\s+.+$", raw_sel)
                    if m_opt and qt == "Summary Completion":
                        sel_ans = m_opt.group(1).upper()
                        method = "inline_wordlist"
                    elif raw_sel:
                        sel_ans = raw_sel
                        method = "inline_text"

                extracted_items[qn] = {
                    "mark_detected": anc["mark"],
                    "selected_answer": sel_ans,
                    "method": method,
                }

        # Assemble structured 1..N question records cross-referenced with official Answer Key
        all_qnums = sorted(set(answer_key.keys()) | set(q_meta.keys()) | set(extracted_items.keys()))
        questions_out: List[Dict[str, Any]] = []
        for qn in all_qnums:
            meta = q_meta.get(qn, {"passage": 1, "type": "Unknown", "subtype": None})
            ak = answer_key.get(qn, {})
            ex = extracted_items.get(qn, {})
            sel = ex.get("selected_answer")
            cor = ak.get("answer")
            mark = ex.get("mark_detected")
            is_c = answers_match(sel, cor)
            if is_c is None and mark in ("correct", "incorrect"):
                is_c = (mark == "correct")

            err_cause = None
            err_conf = "uncertain"
            if is_c is False:
                err_cause, err_conf = infer_error_cause_from_evidence(meta["type"], sel, cor, ak.get("explanation", ""))

            questions_out.append({
                "question_number": qn,
                "passage_or_section": meta["passage"],
                "question_type": meta["type"],
                "question_subtype": meta["subtype"],
                "selected_answer": sel,
                "correct_answer": cor,
                "is_correct": is_c,
                "mark_detected": mark,
                "error_category": meta["type"] if is_c is False else None,
                "error_cause": err_cause,
                "error_cause_confidence": err_conf,
                "verification_status": "verified" if (sel is not None and cor is not None) else "uncertain",
                "verification_note": None if ex.get("method") != "none" else "Could not locate visual mark or selected answer; please verify.",
            })

    reported_band = detect_reported_band(raw_doc["full_text"])
    record = {
        "skill": skill,
        "source_platform": detect_source_platform(raw_doc["full_text"], file_path.name, raw_doc["metadata"]),
        "test_name": detect_test_name(raw_doc["full_text"], file_path.name, raw_doc["metadata"]),
        "test_date": detect_test_date(raw_doc["full_text"], file_path.name, raw_doc["metadata"]),
        "duration_seconds": detect_duration_seconds(raw_doc["full_text"]),
        "reported_band": reported_band,
        "band_source": "platform" if reported_band is not None else "calculated",
        "extraction_engine": "local_layout_verifier",
        "extraction_confidence": "high" if len(questions_out) >= 35 and all(q["selected_answer"] for q in questions_out) else "medium",
        "is_scanned": False,
        "file_name": file_path.name,
        "file_hash": compute_sha256(file_path),
        "questions": questions_out,
        "criterion_scores": [],
        "feedback_issues": [],
    }
    return validate_and_reconcile(record)


# ---------------------------------------------------------------------------
# Writing / Speaking / Generic Text Assessment Extractor (Fallback)
# ---------------------------------------------------------------------------

def extract_assessment_from_text(raw_doc: Dict[str, Any], file_path: Path, skill: str) -> Dict[str, Any]:
    text = raw_doc["full_text"]
    lower = text.lower()
    is_teacher = bool(re.search(r"teacher|examiner|instructor|tutor|mentor|marked by|feedback from", lower))
    score_source = "teacher" if is_teacher else "ai_estimate"

    # Task type / Part detection
    task_type = None
    if skill == "writing":
        if re.search(r"task\s*1", lower) and not re.search(r"task\s*2", lower):
            task_type = "Task 1"
        elif re.search(r"task\s*2", lower) and not re.search(r"task\s*1", lower):
            task_type = "Task 2"
        elif re.search(r"task\s*1", lower) and re.search(r"task\s*2", lower):
            task_type = "Task 1 & 2"
    elif skill == "speaking":
        parts = [p for p in ("Part 1", "Part 2", "Part 3") if p.lower() in lower]
        task_type = "Full Mock" if len(parts) >= 3 else (", ".join(parts) if parts else "Full Mock")

    # Criterion score extraction
    criterion_patterns = {
        "TA": r"(?:task achievement|\bTA\b)[^\d]{0,18}([0-9](?:[.,][05])?)",
        "TR": r"(?:task response|\bTR\b)[^\d]{0,18}([0-9](?:[.,][05])?)",
        "CC": r"(?:coherence(?:\s*(?:and|&)\s*cohesion)?|\bCC\b)[^\d]{0,18}([0-9](?:[.,][05])?)",
        "FC": r"(?:fluency(?:\s*(?:and|&)\s*coherence)?|\bFC\b)[^\d]{0,18}([0-9](?:[.,][05])?)",
        "LR": r"(?:lexical resource|vocabulary|\bLR\b)[^\d]{0,18}([0-9](?:[.,][05])?)",
        "GRA": r"(?:grammatical range(?:\s*(?:and|&)\s*accuracy)?|grammar|\bGRA\b)[^\d]{0,18}([0-9](?:[.,][05])?)",
        "PR": r"(?:pronunciation|\bPR\b)[^\d]{0,18}([0-9](?:[.,][05])?)",
    }
    valid_codes = ["TA", "TR", "CC", "LR", "GRA"] if skill == "writing" else ["FC", "LR", "GRA", "PR"]
    c_scores = []
    for code in valid_codes:
        m = re.search(criterion_patterns[code], text, re.I)
        if m:
            val = float(m.group(1).replace(",", "."))
            if 0.0 <= val <= 9.0:
                c_scores.append({"criterion_code": code, "score": val, "score_source": score_source, "evidence_note": f"Extracted from {file_path.name}"})

    # Feedback issue tagging (compact category labels — NO full essays copied)
    issue_keywords = {
        "Insufficient task coverage": r"not fully address|miss(?:ed|ing) part|insufficient.*task",
        "Weak idea development": r"underdeveloped|develop your ideas|needs more explanation|unsupported",
        "Unclear paragraph organization": r"paragraph(?:ing)?|unclear organization|structure",
        "Inappropriate vocabulary": r"inappropriate word|wrong word choice|awkward phrasing|register",
        "Repeated vocabulary": r"repetit(?:ion|ive)|overuse.*word|same words",
        "Incorrect collocations": r"collocation|unnatural combination",
        "Grammatical errors": r"grammar|grammatical|tense|article|subject[- ]verb|run-on|fragment",
        "Inaccurate paraphrasing": r"paraphras",
        "Weak overview or key-feature selection": r"overview|key feature",
        "Hesitation and long pauses": r"hesitat|long pause|filler",
        "Underdeveloped answers": r"too short|expand your answer|brief answer",
        "Pronunciation and word stress": r"word stress|intonation|ending sound|pronunciation",
        "Difficulty developing abstract ideas (Part 3)": r"abstract|part 3",
    }
    allowed = WRITING_ISSUE_CATEGORIES if skill == "writing" else SPEAKING_ISSUE_CATEGORIES
    feedback_issues = []
    for cat, pat in issue_keywords.items():
        if cat in allowed and re.search(pat, lower):
            feedback_issues.append({
                "category": cat,
                "severity": "medium",
                "evidence_summary": f"Mentioned in {file_path.name} feedback ({score_source}).",
                "source_type": "teacher" if is_teacher else "ai_analysis",
                "part_or_task": task_type,
            })

    reported_band = detect_reported_band(text)
    if reported_band is None and c_scores:
        avg_s = sum(c["score"] for c in c_scores) / len(c_scores)
        reported_band = round(avg_s * 2) / 2

    record = {
        "skill": skill,
        "source_platform": detect_source_platform(text, file_path.name, raw_doc["metadata"]),
        "test_name": detect_test_name(text, file_path.name, raw_doc["metadata"]),
        "test_date": detect_test_date(text, file_path.name, raw_doc["metadata"]),
        "duration_seconds": detect_duration_seconds(text),
        "reported_band": reported_band,
        "band_source": score_source if reported_band is not None else "unknown",
        "task_type": task_type,
        "course_material": detect_source_platform(text, file_path.name, raw_doc["metadata"]),
        "topic": None,
        "pronunciation_evaluable": bool(is_teacher),
        "extraction_engine": "local_layout_verifier",
        "extraction_confidence": "medium" if c_scores else "low",
        "is_scanned": raw_doc["is_scanned"],
        "file_name": file_path.name,
        "file_hash": compute_sha256(file_path),
        "questions": [],
        "criterion_scores": c_scores,
        "feedback_issues": feedback_issues,
    }
    return validate_and_reconcile(record)


def extract_document_local(file_path: Path, skill_override: Optional[str] = None) -> Dict[str, Any]:
    raw_doc = extract_raw_document(file_path)
    skill = skill_override or detect_skill(raw_doc["full_text"], file_path.name, raw_doc["metadata"])
    if raw_doc["file_type"] == "pdf" and skill in ("reading", "listening"):
        return extract_reading_or_listening_from_pdf(file_path, skill)
    return extract_assessment_from_text(raw_doc, file_path, skill)
