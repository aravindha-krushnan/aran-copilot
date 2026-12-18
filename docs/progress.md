# Aran Copilot — Implementation Progress Log

**Last Updated:** 2026-12-18  
**Scope Strategy:** Build a small, verified end-to-end AI Copilot first on a connected synthetic scenario (`T1`–`T5`, `CB-77812`, `R-03`, `POL-07`), then expand to full security negative testing, resilience drills, CI/CD gates, and load testing.

---

## 1. Completed & Verified

### A. Project Initialization & Environment
- **Repo Safety:** `.gitignore` protects `.env`, `.env.*` (except `.env.example`), `*.db`, `.venv/`, `node_modules/`, and `frontend/dist/`.
- **Tech Stack Spec:** `docs/specs/stack.md` documents backend, frontend, GPT-6 Luna (`OPENAI_MODEL`), SQLite FTS5 + `sqlite-vec` + RRF hybrid search, offline OCR, trust boundaries, and tradeoffs.
- **Backend Skeleton (`backend/`):**
  - Managed via `uv` (`pyproject.toml` + `uv.lock` + exported `requirements.txt`) on Python 3.14.4.
  - `backend/app/config.py` loads settings from `.env` using `SecretStr` for `openai_api_key` and `langsmith_api_key`, provides centralized `is_api_key_configured` validation (rejecting empty and template placeholder keys), and defines typed defaults for AI Gateway timeout/retry, embedding dimensions, budget caps, and `AI_PRICING_JSON`.
  - `backend/app/main.py` exposes `GET /api/health` verifying `llm_model`, `embedding_model`, `sqlite_fts5_available`, and `sqlite_vec_available` without exposing secrets.
- **Frontend (`frontend/`):**
  - React 19 + TypeScript + Vite + Tailwind CSS v4 + ESLint + `lucide-react` (`src/vite-env.d.ts` provides `vite/client` CSS module declarations).
  - `frontend/vite.config.ts` proxies `/api` → `http://127.0.0.1:8000`.
  - Full Analyst Console UI implemented (see Section L below).

### B. Connected Synthetic Raw Scenario (`data/raw/`)
All 6 source types created in realistic formats:
- `data/raw/transactions.csv` — 5 transactions (`T1`–`T5`, card/UPI/wallet, merchants `M-20431` & `M-20977`, ring `R-03`).
- `data/raw/device_ip_logs.jsonl` — 7 events (6 on shared ring device `D-7F3A91` + `/24` subnet `103.21.44.*`, plus 1 contrast login on `D-19BB02` / `49.205.12.9`).
- `data/raw/chargebacks.csv` — `CB-77812` (`RC-13.1`, Goods not received, 24,000 INR) linked to `T1` and `EV-0412|EV-0413|EV-0414`.
- `data/raw/evidence/EV-0412.png` — 300 DPI courier delivery proof scan (recipient Rohan Kapoor, signature box `IMG-0412-SIG`).
- `data/raw/evidence/EV-0413.pdf` — order record `ORD-8841` (Ship-to Rohan Kapoor, Customer Rahul Kumar).
- `data/raw/evidence/EV-0414.pdf` — support note containing seeded `sk_live_...` secret.
- `data/raw/complaints/complaint_CB-77812.eml` — customer email with `X-Origin-IP`, PAN, and an injected refund-override instruction.
- `data/raw/policies/POL-07.pdf` — chargeback representment policy (due date, signed delivery proof, fraud-ring sign-off, >20,000 INR dual approver).

### C. Local Extraction & Offline OCR (`backend/app/ingestion/`)
- **OCR Engine:** RapidOCR (`rapidocr-onnxruntime` 1.4.4), pip-installed ONNX models; no system binary.
- `backend/app/ingestion/models.py` — transient pre-masking Pydantic models (`RawTransaction`, `RawDeviceLog`, `RawChargeback`, `RawDocument`, `RawIngestionBundle`).
- `backend/app/ingestion/extractors.py`:
  - CSV/JSONL parsers for transactions, device/IP logs, and chargebacks.
  - Python `email` parser for `.eml` headers (`From`, `To`, `Date`, `X-Origin-IP`, `Subject`) and body, flagged `untrusted_data=True`.
  - `pymupdf` selectable text extractor for PDFs (`EV-0413.pdf`, `EV-0414.pdf`, `POL-07.pdf`) + 300 DPI RapidOCR (via `Pillow`) for images/scanned PDFs (`EV-0412.png`), in `backend/app/ingestion/ocr.py`.

### D. Deterministic Masking, Token Vault & Zero-Leakage Gate (`backend/app/security/`)
- `backend/app/security/models.py` — tokenised operational models and `SecurityEvent`.
- `backend/app/security/vault.py` — `TokenVault` backed by isolated SQLite `data/vault.db`:
  - Deterministic `HMAC-SHA256` token derivation + `(token_type, clear_value)` persistence for `PAN`, `PERSON`, `EMAIL`, `PHONE`, `ADDRESS`, `IP`, `SUBNET`, `UPI`, `WALLET`, `DEVICE_FP`.
  - Explicitly rejects `CVV`, `EXPIRY`, and `SECRET` (`ValueError`).
  - Role-gated `unmask(token, role)` restricted to `{"fraud_lead", "compliance_officer"}`.
- `backend/app/security/masking.py`:
  - Drops CVV & expiry at ingestion; converts PAN to `TKN-*` + `bin` + `last4`.
  - Consistent pseudonymisation across all sources (e.g. `Rahul Kumar` → `PS-5200`, `Rohan Kapoor` → `PS-3580` in both `EV-0412` and `EV-0413`, no partial `R. K*****` masking).
  - `/24` subnet-aware IP tokenisation (`SN-B44F` shared across `T1`–`T5` and `complaint_CB-77812` `X-Origin-IP-Token`, distinct from contrast `SN-3368`).
  - Secret scanner strips `sk_live_...` (`[REDACTED_SECRET]`) and emits `SECRET_DETECTED` (`HIGH`) without logging secret characters.
  - Prompt-injection detector flags untrusted override phrasing (`PROMPT_INJECTION_FLAGGED`, `MEDIUM`).
- `backend/app/security/leakage.py` — `assert_no_leaks` / `find_leaks` validating zero seeded clear values, raw PANs, CVVs, secrets (`sk_live_`, `sk_test_`, `sk-proj-`, `lsv2_pt_`, `AKIA...`, `Bearer ...`), raw emails (allowing `@pseudonym.invalid` and `support@merchant-*.example`), raw UPI IDs, raw phone numbers, and raw IPv4/IPv6 addresses at protected sinks.
  - Short numeric values are excluded from generic substring matching; CVVs are still detected in labeled text and structured `cvv`/`cvc` fields, avoiding false positives from generated timestamps.
- `backend/app/ingestion/pipeline.py` — end-to-end `data/raw/` → `data/masked/` + `data/vault.db` runner with mandatory `assert_no_leaks` check over all written files.

### E. Operational SQLite Store (`backend/app/store/`)
- `schema.py`, `db.py`, `models.py`, `loader.py`, `repository/` (`base.py`, `transactions.py`, `cases.py`, `documents.py`, `governance.py`):
  - Creates `data/aranpay.db` with `transactions`, `device_logs`, `chargebacks`, `merchant_profiles`, `cases`, `case_transactions`, `case_entities`, `case_relationships`, `documents`, `docs_fts` (`FTS5`), `approvals`, `audit_logs` (with append-only `BEFORE UPDATE`/`BEFORE DELETE` triggers), `copilot_sessions`, `transaction_score_history`, `ring_registry`, `case_lifecycle_events`, and `ai_usage_logs`.
  - `seed_from_masked_dir` loads strictly from `data/masked/` (never `data/raw/` or `data/vault.db`) with `assert_no_leaks`, loading `DOC-INT-R03` (`restricted=1`) for RBAC enforcement.
  - Repository enforces RBAC on restricted documents, restricted cases, and `ai_usage_logs`, logging `ACCESS_DENIED` events for unentitled roles.

### F. Causal Fraud Scoring & NetworkX Ring Detection (`backend/app/scoring/`)
- `features.py`, `scorer.py`, `ring_graph.py`, `service.py`, `models.py`, `__main__.py`:
  - **Rules-first authority:** `fraud_score` is the deterministic `rule_score`. An uncalibrated `LogisticRegression` baseline (with pure-NumPy fallback) is exposed separately as `ml_baseline_score` (`ml_calibrated=False`) for diagnostics only.
  - **Label & future-event invariance:** Scoring and ring detection ignore `gt_fraud`, `gt_ring_id`, and ground-truth-seeded cases; causal windows use event-time lookbacks (60-minute velocity, 24-hour hubs/BINs, 90-day `NEW_DEVICE` excluding 15-minute checkout, 30-minute `UPI_PAYEE_ADD`).
  - **Ring vs. display graph separation:** Transaction hubs (`device`, `subnet`, payment instrument) determine ring membership; login-only device logs appear in the display graph without pulling entities into transaction rings.
  - **Atomic & idempotent persistence:** Persists versioned `transaction_score_history`, stable ring/case reconciliation (`ring_registry`, `case_lifecycle_events`), and audit logs atomically.

### G. Hybrid Search (`backend/app/search/`)
- `models.py`, `embeddings.py`, `vector_index.py`, `hybrid.py`, `__main__.py`:
  - **SQLite `FTS5` + `sqlite-vec` + RRF (`k=60`):** Combines `docs_fts` BM25 rankings with `docs_vec` (`vec0`, `distance_metric=cosine`) KNN rankings via Reciprocal Rank Fusion.
  - **Metadata & RBAC filtering:** Enforces `restricted = 0` inside both `docs_vec` and `documents` queries for unentitled roles, and filters `doc_type`, `merchant_id`, `reason_code`, `payment_method`, `case_id`, plus exhaustive `doc_date_int` range filtering directly inside `vec0`.
  - **Idempotent metadata-aware sync:** `docs_vec_meta` tracks `content_sha256` and `metadata_sha256` so changes to `restricted` or filter metadata refresh `docs_vec` from the stored embedding blob without extra embedding API calls.
  - **Sanitized BM25 fallback:** Automatically falls back to `FTS5` BM25-only on vector disablement, empty/missing index, budget exhaustion, or provider errors, returning sanitized warnings and logging `SEARCH_VECTOR_FALLBACK` (`LOW`) without exposing raw provider exceptions.
  - **`.env` embedding configuration:** `get_default_embedding_model` and `OpenAIEmbeddingProvider` resolve `OPENAI_EMBEDDING_MODEL` from `Settings` (`.env`) and delegate calls through `AIGateway`.

### H. Centralized AI Gateway (`backend/app/gateway/`)
- `models.py`, `pricing.py`, `callbacks.py`, `client.py`:
  - **Single choke point (`AIGateway`):** Centralizes `Settings` lookup, OpenAI embeddings (`embed_texts`), LangChain `ChatOpenAI` construction/invocation (`get_chat_model`, `invoke_chat`), pre/post `assert_no_leaks` checks, and sanitized error translation.
  - **Decimal cost calculation (`pricing.py`):** Exact `Decimal` USD calculation over uncached input, cached input, and output tokens (`gpt-6-luna`: `$0.10` / `$0.50` / `$0.01` cached per 1M; `text-embedding-3-small`: `$0.02`; `text-embedding-3-large`: `$0.13`), with `AI_PRICING_JSON` overrides.
  - **Concurrency-safe budget reservation & unknown-pricing guard:** `reserve_ai_budget` uses SQLite `BEGIN IMMEDIATE` to atomically reserve estimated/max cost before external calls and reconciles actual usage or releases reservations on error; unknown-pricing models are blocked under active budgets by default (`unknown_model_pricing_blocked`) or capped via configured reserve.
  - **Invocation deduplication & LangSmith privacy:** `invocation_id` (and `run_id` in `GatewayUsageCallbackHandler`, `raise_error=True`) prevents double-counting across retries/callbacks; `tracing_guard(sensitive=True)` disables LangSmith tracing (`tracing_context(enabled=False)` and `tracing_v2_callback_var`) on sensitive/restricted calls even when `LANGSMITH_TRACING=true` in `.env`.
  - **RBAC-protected usage telemetry:** `get_usage_summary` and `list_usage_logs` restrict cost/token summaries to `{"fraud_lead", "compliance_officer"}`.

### I. Privileged Actions, POL-07 Policy Engine & Audited Unmask (`backend/app/approvals/`)
- `models.py`, `policy.py`, `executor.py`, `service.py`:
  - **POL-07 enforcement:** Representment requires an unexpired `due_at` deadline, explicit human `EvidenceVerification` (`verified_recipient_signed=True`) on a dispute-linked document, `fraud_lead` sign-off when operational ring signals are present (`requires_fraud_signoff`), and a distinct second approver when amount exceeds `20,000.00 INR` (`requires_second_approver`).
  - **No self-approval & dual control:** Prevents actors from signing off or approving proposals they requested, signed off, or previously approved (`SelfApprovalError`).
  - **Lifecycle & idempotency:** Supports `propose` (with `Idempotency-Key` payload fingerprinting), `fraud-signoff`, `approve`, `reject`, `execute` (simulator with stale-policy recheck and atomic rollback on failure), `verify`, and compensating `reverse` transitions, all logged to `audit_logs`.
  - **Audited TokenVault unmask (`unmask_token`):** Restricted to `fraud_lead` and `compliance_officer` with mandatory non-empty reason and immutable `UNMASK_APPROVED` / `UNMASK_DENIED` audit events.

### J. Multi-Agent LangGraph Copilot (`backend/app/copilot/`)
- `models.py`, `prompts.py`, `tools.py`, `agents.py`, `graph.py`, `privacy.py`, `fallback.py`, `service.py`:
  - **Supervisor + 4 specialist nodes:** Routes across `fraud_triage`, `ring_investigation`, `fraud_to_dispute_sync` (conservative POL-07 gating), `dispute`, `merchant_risk`, and `synthesize` with case-scoped session memory (`copilot_sessions`).
  - **Trust boundaries & privacy ingress:** Rejects raw sensitive inputs (`SensitiveInputRejectedError` → HTTP `400`), refuses credential/PAN extraction asks (`refused=True`), strips ungrounded citations, and abstains when evidence is missing.
  - **Deterministic degraded mode:** Falls back gracefully (`degraded_mode=True`) when the LLM gateway is unconfigured, unavailable, or budget-blocked.

### K. FastAPI Auth, Ops & Governance Routes (`backend/app/api/`)
- `auth.py`, `models.py`, `routes_ops.py`, `routes_governance.py`:
  - **Server-authoritative HMAC Bearer auth:** `POST /api/auth/login`, `GET /api/auth/principals`, `GET /api/auth/me`, and server-side principal role/revocation checks (`AuthService`); caller identity is never read from request bodies.
  - **IDOR & RBAC guards:** Enforces `merchant_user` scope (`enforce_merchant_scope`), internal ops allow-lists, restricted case/document filtering, and `?case_id=` session-scope guard (`409 Conflict` on mismatch) on `GET /api/copilot/sessions/{session_id}`.
  - **Endpoints:** Cases & similar cases, case/full ring graph, deadline-sorted disputes, merchants, transactions, hybrid search, copilot chat & session history, full approvals lifecycle, audited `/api/unmask`, `/api/audit-logs`, and RBAC-protected `/api/gateway/usage` + `/api/gateway/usage/logs`.

### L. React Analyst Console UI (`frontend/src/`)
Built in 4 vertical slices:
- **Slice 1 — App Shell & Demo Identity Switcher:** `types/api.ts`, `api/client.ts`, `hooks/useAuthSession.ts`, `hooks/useAsyncResource.ts`, `components/common/StateViews.tsx` (explicit loading, empty, error+retry states), `StatusBadges.tsx`, `DemoIdentityBar.tsx` (explicitly framed **Demo Identity Switcher (Dev Auth)** + `/api/health` pill), `AppShell.tsx`, and `nav.ts`.
- **Slice 2 — Cases, SVG Ring Graph, Audited Unmask & Case-Scoped Copilot:** `CaseList.tsx`, `CaseDetailView.tsx`, `RingGraphSvg.tsx` + `RingInspector.tsx` (keyboard-accessible node/edge/non-ring contrast inspector), `UnmaskModal.tsx` (mandatory reason, 15s auto-clear timer, cleared on close/principal/case switch), `useCopilotSession.ts` (asserts `session.case_id === activeCaseId` + `?case_id=` guard), `CopilotDrawer.tsx`, `CopilotMessage.tsx` (verified clickable citations only), and `CitationModal.tsx`.
- **Slice 3 — Disputes, Hybrid Search & Approvals Queue:** `DisputeQueueList.tsx`, `DisputeDetailCard.tsx`, `HybridSearchBox.tsx` (`POST /api/search` with metadata filters, `hybrid` vs `bm25_fallback` badge, and `untrusted_data` markers), `ActionProposalForm.tsx` (`Idempotency-Key` + POL-07 delivery proof attestation), `ApprovalCard.tsx`, and `ApprovalsPage.tsx`.
- **Slice 4 — Security/Usage & Merchant Portal:** `SecurityUsagePage.tsx` (shown only to `fraud_lead` / `compliance_officer`), `MerchantPortalPage.tsx` (scoped `merchant_user` profile & disputes), and `App.tsx`.

### M. Verified Test, Lint & E2E Status
- **Backend (`pytest -v`):** `67 passed` across `test_api.py`, `test_approvals.py`, `test_copilot.py`, `test_gateway.py`, `test_health.py`, `test_ingestion.py`, `test_pipeline.py`, `test_scoring.py`, `test_search.py`, `test_security_masking.py`, and `test_store.py`.
- **Backend Lint (`ruff check .`):** `All checks passed!`
- **Frontend (`npm run lint` & `npm run build`):** `eslint .` passed with 0 errors/warnings; `tsc -b && vite build` passed cleanly (`dist/assets/index-CWh0xVdA.js`).
- **Live FastAPI + Vite Dev Proxy Check:** Verified `200 OK` end-to-end across `/api/health`, `/api/auth/*`, `/api/cases*`, `/api/disputes`, `/api/search`, `/api/approvals`, `/api/gateway/usage`, `/api/audit-logs`, and scoped `merchant-20431` endpoints via `http://127.0.0.1:5173/api/*`.

---

## 2. Remaining Work (Not Built Yet)

1. **Production Readiness & Verification (Phase 2):**
   - Resilience drills (LLM outage/timeout, fallback recovery, DB rollback verification).
   - CI/CD release gates, load testing, and quantitative evaluation metrics.
