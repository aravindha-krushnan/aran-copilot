# Release Notes — Proof of Concept Snapshot

**Version:** 0.1.0 (proof of concept; `backend/pyproject.toml`)
**Snapshot date:** 2026-12-18
**Baseline commit:** `d5e5496`
**Status:** Not for production use. Synthetic data only.

## Highlights

- End-to-end flow: raw synthetic sources → masking → operational store → scoring and ring detection → hybrid search → multi-agent copilot → POL-07 approvals → audited unmask.
- Local OCR with RapidOCR. The system no longer needs a Tesseract install.
- Zero-leakage gate on every written output and on every call to the AI Gateway.
- Golden evaluation dataset with 20 rows covering scoring, search and RBAC, POL-07, and copilot safety.

## Changes in This Snapshot

- **Replaced Tesseract with RapidOCR** (`rapidocr-onnxruntime` 1.4.4) for image and scanned-PDF OCR.
  - New module: `backend/app/ingestion/ocr.py`.
  - `backend/app/ingestion/extractors.py` no longer imports `pytesseract` or checks for a Tesseract binary.
  - Removed `TesseractNotInstalledError` and `configure_tesseract`.
  - Dependency change: `pytesseract` removed; `rapidocr-onnxruntime` and its transitive packages (`opencv-python`, `pyclipper`, `shapely`, `six`, `tqdm`) added to `pyproject.toml`, `uv.lock` and `requirements.txt`.
  - Tests updated to run real OCR on `EV-0412.png`. The Tesseract-missing fallbacks were removed.
  - Documentation updated: `README.md`, `HOW_TO_RUN.md`, `docs/progress.md`, `docs/specs/stack.md`.
- **Added production-readiness pack** under `docs/production-readiness/`.

## Verification

- Backend tests: 72 passed (2026-12-18).
- Ruff: passed on the files changed for the OCR change.
- Scanned PDF: verified by a one-off manual check. Not in the automated suite.

## Setup Changes

- No Tesseract install is needed. OCR is installed with the backend dependencies.
- Install backend dependencies with `uv sync` in `backend/`.
- `.env` should set `OPENAI_API_KEY`, `OPENAI_MODEL`, `OPENAI_EMBEDDING_MODEL`. For any environment other than local development, also set `AUTH_SIGNING_SECRET` and `VAULT_HMAC_KEY` (see R-01 — these must become required before release).

## Known Issues

| ID | Issue | Workaround |
| :-- | :--- | :--- |
| KI-01 | Development signing and vault keys are used when not set in the environment. | Set both keys in `.env` locally. Do not reuse the development values anywhere else. |
| KI-02 | Demo identity switcher is visible in the UI. | Local use only. |
| KI-03 | Handwritten signatures are not transcribed (`IMG-0412-SIG` appears as a label only). | Verify signatures by a human. |
| KI-04 | Scanned-PDF OCR path not covered by the automated suite. | Manual check on change. |
| KI-05 | `deepeval` is a dev dependency with no usage. | None needed; see R-10. |
| KI-06 | Sub-millisecond scoring claim in `docs/specs/stack.md` is not measured. | Treat as unverified. |

## Upgrade Notes

- Anyone with a previous checkout must run `uv sync` in `backend/` to pick up `rapidocr-onnxruntime`.
- Tesseract, if installed, is no longer used and can be removed.
- Reseed `data/aranpay.db` and `data/vault.db` from `data/raw/` if the masking output changed, using the pipeline in the README.

## Next Release Targets

See the blocking items in [nfr-exceptions.md](nfr-exceptions.md): secrets, identity, backup, CI, TLS, and load testing.
