# Architecture

**Snapshot:** 2026-12-18, commit `d5e5496`
**Scope:** Local proof of concept running on a single machine, using synthetic data.

## 1. Context

Aran Copilot supports payment fraud triage, fraud-ring correlation, chargeback representment drafting, and dual-approved privileged actions. It has three kinds of users, named by role in the code: analysts (`fraud_lead`, `compliance_officer`), merchant users (`merchant_user`, scoped to one merchant), and internal operations users.

External dependencies:

- **OpenAI API:** chat model (`OPENAI_MODEL`) and embeddings (`OPENAI_EMBEDDING_MODEL`), called only through the AI Gateway.
- **LangSmith:** optional tracing, controlled by `LANGSMITH_TRACING`. Disabled for sensitive calls.

No other network dependency is required. OCR runs locally through RapidOCR.

## 2. Components

```text
 Browser (React + Vite, :5173)
        │  /api/* (Vite proxy)
        ▼
 FastAPI (uvicorn, :8000)                     app/main.py
   ├── api/            HMAC bearer auth, IDOR/RBAC guards, routes
   ├── approvals/      POL-07 policy, dual control, simulator, audited unmask
   ├── copilot/        LangGraph supervisor + 4 specialists, degraded fallback
   ├── search/         FTS5 BM25 + sqlite-vec KNN + RRF
   ├── scoring/        Rules-first score, ML diagnostic, NetworkX rings
   ├── gateway/        AIGateway: budgets, pricing, tracing guard, sanitized errors
   ├── store/          Operational SQLite schema + RBAC repositories
   └── security/       Masking, TokenVault, secret scanner, leakage guard
        │
        ▼
 Data stores (local files)
   data/aranpay.db   operational tables, FTS5, sqlite-vec, audit_logs, ai_usage_logs
   data/vault.db     isolated token vault (never read by the LLM or RAG path)
   data/masked/      masked outputs, the only input to the operational store
   data/raw/         synthetic raw inputs (before masking)
```

Offline ingestion pipeline (`app/ingestion/`):

```text
 data/raw/ (CSV, JSONL, EML, PNG, PDF, TXT)
   │  extractors.py: parse; pymupdf text; RapidOCR (ocr.py) for images and scanned PDFs
   ▼
 security/masking.py: drop CVV/expiry, tokenise PAN/names/contacts/IPs, strip secrets,
                      flag prompt injection
   │  vault.py receives clear→token mappings (isolated)
   ▼
 pipeline.py: write data/masked/ → assert_no_leaks() over every output file
   ▼
 store/loader.py: seed data/aranpay.db from data/masked/ only
   ▼
 search/__main__.py: sync documents into docs_fts and docs_vec (embeddings via AIGateway)
```

## 3. Trust Boundaries

| # | Boundary | Enforced by | Evidence |
| :-- | :--- | :--- | :--- |
| TB-1 | Raw data → masked data and vault | `masking.py`, `pipeline.py` with `assert_no_leaks` | `test_pipeline.py`, `test_security_masking.py` |
| TB-2 | Operational store and LLM/RAG → vault | Store loads only from `data/masked/`; vault is a separate file | `test_store.py`, `test_pipeline.py` |
| TB-3 | Application → LLM provider | `AIGateway`: pre- and post-call `assert_no_leaks`, sanitized errors, budget reservation | `test_gateway.py` |
| TB-4 | Application → LangSmith | `tracing_guard(sensitive=True)` disables tracing for sensitive calls | `test_gateway.py` |
| TB-5 | Client → API | HMAC bearer tokens; principal role checked server-side; IDOR and merchant-scope checks | `test_api.py` |
| TB-6 | Untrusted content → agent instructions | Complaints and evidence tagged `untrusted_data`; prompt-injection flagging; citations verified | `test_copilot.py`, golden eval |
| TB-7 | Restricted records → non-entitled roles | Repository and search filters on `restricted`; `ACCESS_DENIED` audit events | `test_store.py`, `test_search.py` |

## 4. Key Flows

**Fraud scoring.** `scoring/service.py` computes `fraud_score` from the deterministic rule engine. The ML baseline is written separately as `ml_baseline_score` with `ml_calibrated=False`. Writes to `transaction_score_history`, `ring_registry`, and `audit_logs` happen in one transaction.

**Hybrid search.** `search/hybrid.py` merges FTS5 BM25 and `sqlite-vec` cosine KNN with RRF (k=60). Restricted documents are excluded inside both queries for unentitled roles. If the vector path fails, it falls back to BM25 only and logs `SEARCH_VECTOR_FALLBACK`.

**POL-07 representment.** `approvals/service.py` checks, in order: unexpired `due_at`; a human `EvidenceVerification` on a dispute-linked document; `fraud_lead` sign-off when ring signals exist; a distinct second approver above 20,000 INR. Propose, approve, execute, verify and reverse are each logged. Execution runs in the simulator and is atomic: a failure rolls back.

**Audited unmask.** `POST /api/unmask` is limited to `fraud_lead` and `compliance_officer`. It requires a non-empty reason and writes `UNMASK_APPROVED` or `UNMASK_DENIED` to the audit log. The UI clears unmasked values after 15 seconds.

**Copilot.** A supervisor routes each request to one of four specialists. Case-scoped sessions are stored in `copilot_sessions`. If the LLM is unconfigured, unavailable, or budget-blocked, the copilot returns a deterministic degraded response (`degraded_mode=True`).

## 5. Data Model (summary)

Operational tables: `transactions`, `device_logs`, `chargebacks`, `merchant_profiles`, `cases`, `case_transactions`, `case_entities`, `case_relationships`, `documents`, `docs_fts`, `docs_vec`, `approvals`, `audit_logs` (append-only via `BEFORE UPDATE` and `BEFORE DELETE` triggers), `copilot_sessions`, `transaction_score_history`, `ring_registry`, `case_lifecycle_events`, `ai_usage_logs`.

Vault: `(token_type, clear_value)` mappings for PAN, PERSON, EMAIL, PHONE, ADDRESS, IP, SUBNET, UPI, WALLET, DEVICE_FP. CVV, expiry and secrets are rejected.

## 6. Deployment Shape (current)

- Single machine, Windows, Python 3.14 via `uv`, Node 25 / npm 11.
- Backend: `uvicorn app.main:app --port 8000`.
- Frontend: Vite dev server on `:5173`, proxying `/api` to the backend.
- CORS allows only `localhost:5173` and `127.0.0.1:5173`.
- No container image, reverse proxy, TLS termination, process manager, or database server.

Target production shape (not built): see [ADR-0001](adr/0001-sqlite-single-node-store.md) for the planned swap to Postgres with pgvector or Qdrant.

## 7. Known Architectural Gaps

- Auth and vault keys default to development values in `app/config.py` (R-01).
- Authentication uses built-in demo principals (R-02).
- Operational store and vault are single-node SQLite files (R-03, ADR-0001).
- No observability beyond the audit tables and optional LangSmith traces (NFR-07).
