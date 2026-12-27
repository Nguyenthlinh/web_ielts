# IELTS Progress Hub v4 — Stage 1 checked backend modules

This is **not a complete v4 application**. It contains the five supplied backend modules with the verified syntax and word-list Summary Completion extraction fixes, plus package markers and a minimal dependency list.

## Setup

```bash
python -m venv .venv
# Windows: .venv\\Scripts\\activate
# macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
```

## Test the Cambridge 21 Reading PDF

```bash
python tests/test_cam21_extraction.py "path/to/Cam 21 test 1 (21-12).pdf"
python tests/test_db_integrity.py
```

Expected for the currently tested Engnovate export: 40 questions, 38 correct, 2 incorrect, calculated Reading band 8.5, with Q32 and Q38 incorrect. The test uses the supplied PDF layout and answer key; other PDF templates still require separate validation. Run commands from the project root.

## Current scope

- Included: config, taxonomies/schema, SQLite persistence, validator, local PDF/DOCX/TXT extractor.
- Error-cause fields remain explicitly uncertain unless learner/teacher evidence is supplied; an incorrect answer alone is not treated as proof of the learner's reasoning.
- Backup includes test records, upload audit history, and analytics snapshots.
- Not included: HTTP API, frontend, AI provider integration, authentication, deployment configuration, or a complete application launcher.
