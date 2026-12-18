# Scope Matrix

**Snapshot:** 2026-12-18, commit `d5e5496`

Status meanings:

- **Verified:** implemented and covered by an automated test that passed on the snapshot date.
- **Built, partly verified:** implemented, with a gap in verification noted in the last column.
- **Not built:** planned or referenced in the docs, but not implemented.
- **Out of scope:** excluded from this phase.

## A. Functional Capabilities

| # | Capability | Status | Evidence | Gap |
| :-- | :--- | :--- | :--- | :--- |
| F-01 | Ingest CSV, JSONL, EML, TXT and MD sources | Verified | `test_ingestion.py` | Synthetic data only |
| F-02 | Extract PDF text (selectable) | Verified | `test_ingestion.py` (`EV-0413`, `EV-0414`, `POL-07`) | — |
| F-03 | OCR images and scanned PDFs (RapidOCR) | Built, partly verified | `test_extract_image_ocr_path` (PNG only) | Scanned-PDF path verified manually, not in suite; handwriting not transcribed |
| F-04 | Deterministic masking and tokenisation | Verified | `test_security_masking.py` | — |
| F-05 | Zero-leakage gate on all written outputs | Verified | `test_pipeline.py`, `test_security_masking.py` | — |
| F-06 | Secret scanner and prompt-injection flagging | Verified | `test_security_masking.py`, golden eval | Pattern-based; not exhaustive |
| F-07 | Operational SQLite store with append-only audit | Verified | `test_store.py` | Single node |
| F-08 | Rules-first fraud scoring with reason codes | Verified | `test_scoring.py`, golden eval | Rules are hand-set, not calibrated on labelled data |
| F-09 | ML baseline (diagnostic only) | Built, partly verified | `test_scoring.py` | Uncalibrated; not used for decisions |
| F-10 | NetworkX ring detection | Verified | `test_scoring.py`, golden eval | Scale untested |
| F-11 | Hybrid search (FTS5 + sqlite-vec + RRF) | Verified | `test_search.py`, golden eval | 19 documents indexed |
| F-12 | BM25 fallback on vector failure | Verified | `test_search.py` | — |
| F-13 | AI Gateway with budget reservation | Verified | `test_gateway.py` | Budgets set in config; no production values chosen |
| F-14 | LangSmith tracing guard for sensitive calls | Verified | `test_gateway.py` | Depends on correct `.env` configuration |
| F-15 | Multi-agent copilot with citations and abstention | Verified | `test_copilot.py`, golden eval | LLM output quality not measured beyond the golden set |
| F-16 | Degraded deterministic copilot mode | Verified | `test_copilot.py` | — |
| F-17 | POL-07 policy engine and dual control | Verified | `test_approvals.py`, golden eval | Policy values hard-coded for this scenario |
| F-18 | Idempotent privileged actions (`Idempotency-Key`) | Verified | `test_approvals.py`, `test_api.py` | — |
| F-19 | Audited unmask with reason | Verified | `test_approvals.py` | — |
| F-20 | HMAC bearer authentication | Built, partly verified | `test_api.py` | Development keys by default (R-01); demo principals (R-02) |
| F-21 | Role and IDOR guards on API | Verified | `test_api.py`, `test_store.py` | — |
| F-22 | Analyst console (cases, ring graph, disputes, approvals, usage) | Built, partly verified | Frontend `lint` and `build` passed (last recorded in `progress.md`); live proxy check recorded | No frontend automated tests |
| F-23 | Merchant portal (scoped) | Built, partly verified | Live proxy check recorded | No frontend automated tests |
| F-24 | Health endpoint without secret disclosure | Verified | `test_health.py` | — |

## B. Engineering and Delivery

| # | Capability | Status | Evidence | Gap |
| :-- | :--- | :--- | :--- | :--- |
| E-01 | Dependency lock (`uv.lock`, exported `requirements.txt`) | Verified | Files regenerated 2026-12-18 | `deepeval` is declared but unused (R-10) |
| E-02 | Backend unit and integration tests | Verified | 72 passed | — |
| E-03 | Backend lint | Verified for changed files | `ruff check` | Full-repo run not repeated for this pack |
| E-04 | Frontend lint and build | Built, partly verified | Last recorded in `progress.md` | Not re-run for this pack |
| E-05 | Golden evaluation dataset | Built, partly verified | 20 rows; four suites | Small set; no quantitative metrics or thresholds |
| E-06 | CI pipeline with quality gates | **Not built** | — | Blocking (NFR-08) |
| E-07 | Load and latency testing | **Not built** | — | Blocking for any load-bearing release (NFR-02) |
| E-08 | Resilience drills (LLM outage, DB rollback) | **Not built** | Listed as remaining in `progress.md` | Blocking (NFR-06) |
| E-09 | Container image and deployment manifests | **Not built** | — | Out of scope for POC |
| E-10 | Backup and restore procedure | **Not built** | — | Blocking (NFR-05) |

## C. Out of Scope for This Phase

- Real customer data, real card data, and PCI DSS assessment.
- Production identity provider integration (SSO, MFA).
- Multi-tenant isolation beyond merchant-scope checks.
- Postgres, pgvector, or Qdrant migration.
- Multi-agent split beyond the current supervisor and four specialists.
- Regulatory reporting and retention schedules.
