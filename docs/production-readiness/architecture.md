# Aran Copilot Architecture

**Reviewed:** 2026-12-18
**Scope:** Current local proof of concept, built around synthetic payment, fraud, and dispute data.

This document describes the implementation in this repository. It distinguishes the running API from the offline preparation jobs and calls out prototype boundaries that matter when interpreting the design. For current production risks and exceptions, see the [risk register](risk-register.md) and [NFR exceptions](nfr-exceptions.md). Architecture decisions are recorded in [ADRs](adr/README.md).

## System at a glance

The application is a single Python API process with a React development frontend. The API constructs the application services and keeps one operational SQLite connection and one separate Token Vault connection. Local CLI jobs prepare data and indexes before the UI uses them. Chat and embedding requests can leave the machine for OpenAI through the AI Gateway; LangSmith tracing is optional.

```mermaid
flowchart LR
  Browser[Browser<br/>React] -->|HTTP /api| Vite[Vite dev server<br/>port 5173]
  Vite -->|proxy /api| API[FastAPI + Uvicorn<br/>port 8000]
  API --> Auth[HMAC demo auth<br/>RBAC + scope checks]
  API --> Services[Application services<br/>cases · approvals · copilot]
  Services --> Repo[Operational repository]
  Repo --> DB[(aranpay.db<br/>SQLite + FTS5 + sqlite-vec)]
  Services --> Vault[TokenVault]
  Vault --> VaultDB[(vault.db<br/>SQLite clear-to-token mappings)]
  Services --> Gateway[AI Gateway<br/>leak checks · budgets · usage]
  Gateway -->|chat / embeddings| OpenAI[OpenAI API]
  Gateway -. optional, guarded .-> LangSmith[LangSmith]

  Raw[data/raw] --> Ingest[Local extract + mask job]
  Ingest --> Masked[data/masked]
  Ingest --> VaultDB
  Masked --> Loader[Store loader]
  Loader --> DB
  DB --> Scoring[Scoring + ring detection job]
  DB --> Index[Vector index sync job]
```

The diagram shows the intended data direction. `data/raw/`, `data/masked/`, and generated database files are local development data, not network services. There is no production deployment topology in this repository.

## Processes and entry points

| Process or job | Entry point | Responsibility |
| --- | --- | --- |
| Frontend development server | `frontend` — `npm run dev` | Serves the React app on port 5173 and proxies `/api` to `127.0.0.1:8000`. |
| Backend API | `backend` — `uvicorn app.main:app` | Builds services in `create_app`, opens the databases, mounts `/api` routes, and serves health and application requests. |
| Background ingestion poller | Started by the default `app.main:app` lifespan | Scans `data/raw/` and `data/masked/` immediately at startup and every 300 seconds by default. Changed raw inputs are masked and loaded; changed masked bundles are loaded directly. |
| Ingestion and masking | `python -m app.ingestion.pipeline` | Extracts raw files, masks sensitive fields, writes `data/masked/`, and checks outputs for leaks. |
| Operational store loader | `python -m app.store` | Loads only masked inputs into the operational database and derives the initial demo cases and documents. |
| Fraud scoring and ring detection | `python -m app.scoring` | Computes transaction scores, detects/reconciles rings, and persists score history and case lifecycle data. |
| Vector index synchronization | `python -m app.search` | Creates or refreshes document embeddings and the `docs_vec` index when an embedding provider is available. |

The API startup initializes the operational schema, connects service objects, and starts the ingestion poller. The poller does its first scan in the background, then waits for the configured interval. Existing CLI commands remain available for manual ingestion, loading, scoring, and index synchronization.

## Runtime components

| Component | Implementation and responsibility |
| --- | --- |
| HTTP/API layer | [`backend/app/main.py`](../../backend/app/main.py), [`backend/app/api`](../../backend/app/api): FastAPI app factory, CORS for the local Vite origins, request validation, route handlers, and response models. |
| Authentication and authorization | [`backend/app/api/auth.py`](../../backend/app/api/auth.py): HMAC-signed bearer tokens resolved against the server-side principal registry; route, role, restricted-record, and merchant-scope checks. The UI’s role capabilities only control presentation; authorization is enforced by the API and repositories. |
| Operational repository | [`backend/app/store`](../../backend/app/store): SQLite schema, transaction handling, row mapping, and role-aware operations over cases, transactions, disputes, documents, approvals, audits, sessions, and AI usage. |
| Ingestion and security | [`backend/app/ingestion`](../../backend/app/ingestion), [`backend/app/security`](../../backend/app/security): local parsing/OCR, deterministic tokenization and masking, secret removal, prompt-injection flagging, leakage checks, and the isolated Token Vault. |
| Scoring and ring graph | [`backend/app/scoring`](../../backend/app/scoring): causal feature extraction, authoritative deterministic rule scoring, an informational uncalibrated ML baseline, NetworkX ring detection, reconciliation, and graph export. |
| Search | [`backend/app/search`](../../backend/app/search): FTS5/BM25 and optional `sqlite-vec` nearest-neighbor retrieval, merged using reciprocal-rank fusion (RRF), with restricted-record filtering and BM25 fallback. |
| AI Gateway | [`backend/app/gateway`](../../backend/app/gateway): the shared provider boundary for chat and embeddings, input/output leakage checks, pricing and budget reservations, usage records, sanitized failure categories, and guarded tracing. |
| Copilot | [`backend/app/copilot`](../../backend/app/copilot): case-bound request/session checks, ingress sanitization, LangGraph supervisor and specialist nodes, constrained tools, citation validation, and deterministic degraded responses. |
| Approvals | [`backend/app/approvals`](../../backend/app/approvals): deterministic policy evaluation, dual-control state transitions, audit records, simulated execution/verification/reversal, and audited token unmasking. |
| Browser application | [`frontend/src`](../../frontend/src): role-aware pages and components, typed API client, session bootstrap, and case-scoped copilot UI. It does not call OpenAI directly. |

## Data preparation and persistence

### Ingestion path

1. Extractors read supported local formats: CSV and JSONL records, EML messages, text, PDFs, and images. PDF text extraction uses PyMuPDF; image/scanned-page OCR uses RapidOCR locally.
2. The masking layer removes detected credentials, tokenizes sensitive identifiers through the Token Vault, masks free text, and flags known prompt-injection phrasing in untrusted documents.
3. The pipeline writes masked records and documents under `data/masked/`, then checks every generated output for known sensitive values and sensitive-data patterns.
4. The store loader checks the masked payloads again before inserting them into `aranpay.db`. Application-facing search, scoring, and copilot tools read from the operational store, not directly from `data/raw/` or the vault.
5. After a successful automatic load, the poller scores operational data and attempts vector index synchronization. Vector indexing sends masked document text to the configured embedding provider through the AI Gateway. The scoring and vector-index CLI commands are still available for manual runs.

When started as `app.main:app`, the backend poller runs the raw-to-masked-to-database path and scores after a successful load. It also detects stable changes to `data/masked/` and loads those masked bundles directly. The masked directory is shared output/input: use complete masked bundles with the expected CSV files and manifest when importing masked data directly. Content fingerprints are stored in `ingestion_checkpoints`, so unchanged inputs are not loaded repeatedly; temporary `.tmp`, `.part`, and `.swp` files are ignored. Files should be written atomically or left unchanged for the configured stability window before they are picked up.

```mermaid
sequenceDiagram
  participant Raw as data/raw
  participant Job as Local ingestion job
  participant Vault as vault.db
  participant Masked as data/masked
  participant Loader as Store loader
  participant DB as aranpay.db
  participant Index as Vector sync job
  participant Gateway as AI Gateway
  participant Provider as Embedding provider

  Raw->>Job: Read and extract records/documents
  Job->>Vault: Persist token mappings
  Job->>Masked: Write masked files and manifest
  Job->>Job: Assert no leaks in outputs
  Masked->>Loader: Read masked-only inputs
  Loader->>Loader: Assert no leaks before persistence
  Loader->>DB: Upsert operational records and FTS documents
  DB->>Index: Read eligible documents
  Index->>Gateway: Embed masked document text
  Gateway->>Provider: Checked and budgeted request
  Provider-->>Gateway: Vectors and usage
  Gateway-->>Index: Vectors
  Index->>DB: Store sqlite-vec rows and metadata
```

### Data stores

| Store | Contents and use |
| --- | --- |
| `data/aranpay.db` | Operational SQLite database. It contains transactions, device logs, chargebacks, merchant profiles, cases and graph records, documents, approvals, audit logs, copilot sessions, scoring history, ring registry/lifecycle events, and AI usage logs. It also contains the FTS5 document index and, when the extension is available and synchronized, the `sqlite-vec` index. |
| `data/vault.db` | Separate SQLite Token Vault storing clear-value-to-token mappings for supported token types. It is accessed by masking and the audited unmask service; copilot tools and search do not query it directly. CVV, expiry, and secret values are rejected as vault token types. |
| `data/raw/` | Local source fixtures for this synthetic scenario. Raw files are inputs to the local ingestion job only. |
| `data/masked/` | Generated masked records, documents, and a document manifest. This is the loader’s input boundary. |

The operational database enables SQLite foreign keys and WAL mode for file-backed connections. The API creates a shared repository over one SQLite connection. Audit rows have database triggers that reject updates and deletes; this is append-only behavior within the local database, not an external tamper-proof audit service.

The loader can create `ground_truth_seed` cases for the synthetic demonstration. The operational scoring and ring-reconciliation path explicitly excludes those seeded cases and does not use ground-truth labels to produce scores. Keep that distinction in mind when inspecting demo data.

## Main application flows

### Fraud triage and ring cases

The scoring job extracts time-causal transaction and device-history features, applies deterministic rules, and stores reason codes with the operational fraud score. The ML baseline is stored separately with `ml_calibrated=false`; it does not change the authoritative score. Ring detection uses transaction/device/network/payment relationships and linked disputes to create or reconcile operational cases, registry entries, and lifecycle events in a database transaction. Case graph data is exported to the UI as typed nodes and relationships and rendered in SVG.

### Hybrid search and citations

The search service runs FTS5/BM25 and, when available, vector KNN over masked operational documents. It merges rankings with RRF. Restricted documents are filtered at repository/search boundaries and checked again after fusion. If vector search or embeddings are unavailable, the request returns BM25 results and records a fallback audit event. Copilot tools register retrieved documents as citation candidates; a final graph node validates cited IDs against that retrieved-source set.

### Copilot turn

1. The API resolves the signed bearer token to the current server-side principal and supplies verified actor context to the copilot service.
2. The service verifies case access and binds each persisted session to its actor and case. It sanitizes the incoming query and prior history before persistence or model use; requests for raw payment or personal data can be refused and audited.
3. A LangGraph input guard precedes the supervisor. The supervisor selects from fraud triage, ring investigation, dispute, and merchant-risk specialists. Specialists read through a constrained tool suite and use the shared search and repository services.
4. Structured model outputs are synthesized, citation IDs are validated, and the answer is checked for leaks before the bounded session history is saved.
5. If the AI Gateway is unavailable or budget-blocked, a deterministic degraded response path uses available operational data and reports degraded mode.

Sensitive context suppresses LangSmith tracing for the graph run. Chat and embedding provider calls pass through the AI Gateway, which checks payloads, reserves configured budget, and records token/cost/status/latency data when available.

### Privileged actions and unmasking

Privileged actions are stored in an approval lifecycle and executed against the local simulator, not a payment network or merchant system. The API exposes propose, fraud-signoff, approve, reject, execute, verify, and reverse transitions. Transitions are checked against current policy and status and recorded in audit logs; idempotency keys protect proposal creation and compare-and-set style updates protect concurrent transitions.

Representment policy checks the dispute deadline, requires cited delivery evidence and an evidence-verification payload stating that recipient-signed proof is present, and requires fraud-lead sign-off when operational ring linkage exists. The policy checks the payload's verifier ID and role against an allowlist, but the proposal route does not bind those fields to the authenticated principal; this is an attestation gate, not independently authenticated evidence review. Actions above INR 20,000 require a distinct second approver. Execution rechecks policy and applies simulator changes within a database transaction. Unmasking is a separate audited operation restricted to `fraud_lead` and `compliance_officer`; it requires a reason. The frontend clears displayed clear values after its short presentation window.

## API and browser surface

All routes use the `/api` prefix. The principal route groups are:

| Route group | Representative endpoints | Purpose |
| --- | --- | --- |
| System and identity | `GET /health`, `GET /auth/principals`, `POST /auth/login`, `GET /auth/me` | Health and local demo identity bootstrap. |
| Cases and graph | `GET /cases`, `GET /cases/{case_id}`, `GET /cases/{case_id}/similar`, `GET /ring-graph`, `GET /cases/{case_id}/ring-graph` | Case lists/details, similar cases, and graph exports. |
| Disputes and operations | `GET /disputes`, `GET /disputes/{dispute_id}`, `GET /merchants`, `GET /merchants/{merchant_id}`, `GET /transactions/{txn_id}` | Dispute queue/details, merchant views, and transaction detail. |
| Search and copilot | `POST /search`, `POST /copilot/chat`, `GET /copilot/sessions/{session_id}` | Hybrid search and case-scoped copilot turns/history. |
| Approvals | `GET /approvals`, `POST /approvals`, and `/approvals/{approval_id}/{fraud-signoff,approve,reject,execute,verify,reverse}` | Approval lifecycle and simulated operations. |
| Governance and telemetry | `POST /unmask`, `GET /audit-logs`, `GET /gateway/usage`, `GET /gateway/usage/logs` | Audited unmask, restricted audit access, and AI usage summaries/logs. |

The browser app has cases, disputes, approvals, security/usage, and merchant portal views. Its demo identity switcher chooses among the server’s built-in personas. The frontend sends bearer tokens via the typed API client; the API remains authoritative for role and merchant scope checks.

## Identity, roles, and trust boundaries

The code defines `fraud_analyst`, `fraud_lead`, `dispute_analyst`, `compliance_officer`, `readonly_viewer`, `merchant_user`, `service_copilot`, and `system` roles. Internal operations routes allow the analyst, lead, dispute analyst, compliance officer, and read-only viewer roles. Merchant users are scoped to one merchant. Restricted cases/documents and unmask are limited to fraud leads and compliance officers. Privileged action permissions are action-specific; service copilot can propose in policy paths but is not a human approver.

The current identity flow is for local demonstration: a caller posts a built-in principal ID to the login endpoint and receives an HMAC-signed bearer token. The server looks up the principal and current role on each request. This is not a password-backed login or an identity-provider integration; the token verifier does not enforce an expiration time. `auth_signing_secret` and `vault_hmac_key` also have known development defaults in [`backend/app/config.py`](../../backend/app/config.py). Do not treat the demo identity flow or defaults as production authentication/key management.

| Boundary | Current enforcement |
| --- | --- |
| Raw data to operational data | Local extract/mask pipeline, output leakage assertion, and masked-only store loader with a second leakage assertion. |
| Operational data to Token Vault | Separate database and service interface; operational repositories, search, and copilot tools do not read clear vault mappings. |
| Application to model provider | AI Gateway is the shared chat/embedding boundary, with pre/post leak checks, budget controls, usage capture, and sanitized error categories. |
| Application to LangSmith | Optional tracing guarded off for sensitive runs/calls. |
| Browser to API | HMAC bearer verification, server-side role resolution, route authorization, restricted data filters, and merchant-scope checks. |
| Untrusted documents to copilot | Documents are marked as untrusted data, prompt-injection attempts are flagged, and citation candidates are checked against retrieved sources. These are mitigations, not a guarantee against all prompt-injection behavior. |
| Evidence-verification attribution | Proposal policy checks verifier fields against an allowed-role list, but the API does not bind those supplied fields to the authenticated principal. |
| Privileged actions | Deterministic policy checks, independent human approval stages, idempotency/concurrency checks, simulator-only execution, and audit records. |

## Configuration and external dependencies

Settings are loaded from the repository-root `.env` by [`backend/app/config.py`](../../backend/app/config.py). The example file documents the primary OpenAI and LangSmith variables. Runtime settings also include:

- Model/provider: `OPENAI_API_KEY`, `OPENAI_MODEL`, `OPENAI_EMBEDDING_MODEL`, `OPENAI_BASE_URL`, timeout, retries, and embedding dimensions.
- Budget/pricing: `AI_DAILY_BUDGET_USD`, `AI_SESSION_BUDGET_USD`, reserve amounts, unknown-pricing behavior, and optional `AI_PRICING_JSON`.
- Tracing: `LANGSMITH_TRACING`, `LANGSMITH_API_KEY`, `LANGSMITH_PROJECT`, and `LANGSMITH_ENDPOINT`.
- Ingestion polling: `INGESTION_POLL_INTERVAL_SECONDS` (default `300`) and `INGESTION_STABILITY_SECONDS` (default `2`).
- Local storage and signing: database paths, `AUTH_SIGNING_SECRET`, and `VAULT_HMAC_KEY` (the latter two currently have development defaults).

OpenAI is required only for live model/embedding behavior; the copilot has a degraded response path and search can fall back to BM25. OCR and document extraction run locally. LangSmith is optional. There is no required cloud storage, message broker, or database server.

## Deployment shape and limitations

The documented development shape is one local machine: Vite on port 5173 and one Uvicorn worker on port 8000, with Vite proxying `/api`. The poller runs inside that backend process; do not run multiple Uvicorn workers against the same input folders without moving ingestion to a separately coordinated worker. CORS is limited to the two local frontend origins. There is no container build, TLS terminator, reverse proxy, production process manager, CI pipeline, distributed database, backup/restore workflow, metrics/alerting stack, or production identity provider in the repository. SQLite and the in-memory NetworkX graph are single-node choices.

This is a synthetic-data proof of concept. The simulator does not submit payment-network actions. The rule thresholds and demo ML baseline are not validated for real fraud operations. The readiness documents track requirements and gaps for any move beyond the local prototype: [risk register](risk-register.md), [NFR exceptions](nfr-exceptions.md), [scope matrix](scope-matrix.md), and [release notes](release-notes.md).

## Related source and design records

- [Technology stack and design choices](../specs/stack.md)
- [Backend API and service factory](../../backend/app/main.py)
- [Operational schema](../../backend/app/store/schema.py)
- [Ingestion and masking pipeline](../../backend/app/ingestion/pipeline.py)
- [Fraud scoring service](../../backend/app/scoring/service.py)
- [Hybrid search service](../../backend/app/search/hybrid.py)
- [Copilot orchestration graph](../../backend/app/copilot/graph.py)
- [Approval policy](../../backend/app/approvals/policy.py)
- [Production architecture decisions](adr/README.md)
