# ADR-0003: Local OCR with RapidOCR instead of Tesseract

**Status:** Accepted. Supersedes the Tesseract choice in `docs/specs/stack.md`.
**Date:** 2026-12-18

## Context

Evidence includes a scanned courier proof (`EV-0412.png`) that must be read offline before masking, because unmasked evidence must not leave the machine. The original design used the Tesseract binary through `pytesseract`. Tesseract is a system install. The project owner's machine does not allow installing system software or downloading it from outside the project, so the system could not run OCR at all.

## Decision

Use RapidOCR (`rapidocr-onnxruntime` 1.4.4), a pip-installed package that runs ONNX models locally. Keep the OCR code behind one function, `ocr_image()` in `backend/app/ingestion/ocr.py`. The engine is created once and reused.

## Consequences

- No system install and no `PATH` configuration. OCR is installed with the backend dependencies.
- The OCR engine runs locally, so unmasked evidence stays on the machine.
- On `EV-0412.png`, RapidOCR read every printed line with confidence 0.97 to 1.00. The handwritten signature is not transcribed, as before.
- The OCR call is about 6.8 seconds for one PNG on the development machine. That is acceptable for ingestion, but not measured under load (NFR-02).
- Accuracy on real scans is not measured (R-06, NFR-12).
- Added dependencies: `opencv-python`, `pyclipper`, `shapely`, `six`, `tqdm`.
- Previously a missing binary made image OCR fail at runtime. Now the dependency is part of the lock, so a missing OCR engine is an install error, not a runtime one.

## Alternatives Considered

- **Keep Tesseract.** Rejected: requires a system install the target machine cannot perform.
- **EasyOCR.** Rejected: pulls in PyTorch and downloads models on first use.
- **Multimodal LLM OCR.** Rejected: sends unmasked evidence to an external provider.
- **BLIP-2 captioning.** Rejected: a captioning model, not an OCR engine. It cannot read text.

## Revisit When

OCR accuracy on representative scans falls below the agreed threshold, or a requirement to transcribe handwriting appears.
