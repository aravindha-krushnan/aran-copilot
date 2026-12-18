# Aran Copilot — Production-Readiness Evidence Pack

**Snapshot date:** 2026-12-18
**Baseline commit:** `d5e5496` (`feat: replace Tesseract with RapidOCR for local OCR and PDF parsing`)
**Verdict:** **Not production-ready.** The system is a verified proof of concept on a synthetic dataset. Several controls that production would require are missing or use development defaults (see [risk-register.md](risk-register.md), R-01 to R-03).

## Contents

| Document | Purpose |
| :--- | :--- |
| [architecture.md](architecture.md) | Components, data flow, trust boundaries, deployment shape |
| [adr/](adr/README.md) | Architecture Decision Records (7 accepted decisions) |
| [scope-matrix.md](scope-matrix.md) | What is built, how it is verified, and what is out of scope |
| [nfr-exceptions.md](nfr-exceptions.md) | Non-functional requirements not met, with the reason and the required follow-up |
| [risk-register.md](risk-register.md) | Open risks with rating, mitigation, and owner status |
| [release-notes.md](release-notes.md) | What this snapshot contains, known issues, and setup changes |

## Evidence Summary

| Check | Result | How it was run |
| :--- | :--- | :--- |
| Backend tests | **72 passed** | `backend\.venv\Scripts\python.exe -m pytest -q` (2026-12-18, after RapidOCR change) |
| Lint, changed backend files | Passed | `ruff check` on `app/ingestion`, and the three ingestion/masking test files |
| Lint, full backend and frontend | Last recorded passing in [progress.md](../progress.md); not re-run for this pack | `ruff check .`, `npm run lint`, `npm run build` |
| Golden evaluation dataset | 20 rows in `data/eval/golden_eval.jsonl`; four suites in `test_golden_eval.py` | Included in the 72 passing tests |
| Scanned-PDF OCR | Verified by a one-off manual check (image-only PDF built from `EV-0412.png`); **not covered by a test** | Manual, 2026-12-18 |
| CI pipeline | **None** in the repository | No `.github/`, `.gitlab-ci.yml`, or equivalent |
| Load or latency testing | **None** | No benchmark or load-test harness |

## How to Use This Pack

- Treat **Open** risks as blockers for any non-synthetic deployment.
- Treat NFR exceptions marked **Blocking** as release gates.
- Each ADR records the alternatives considered. Revisit an ADR when its listed trigger occurs.
- Update the scope matrix and release notes with each release. Do not edit the snapshot date in place; add a new snapshot.
