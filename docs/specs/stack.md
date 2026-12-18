# Aran Copilot — Technology Stack & Design Choices

**Workspace:** `C:\Users\rgak2\Desktop\poc\aran-copilot`  
**Phase 1 Goal:** Build a small, working end-to-end AI Fraud & Dispute Operations Copilot on a connected synthetic dataset before expanding to full security/resilience/CI-CD verification.

---

## 1. Selected Stack

| Layer | Choice | Notes |
| :--- | :--- | :--- |
| **Package & Env Management** | `uv` (Python), `npm` (Frontend) | Python 3.x + Node v25 / npm 11 |
| **Backend API** | **Python + FastAPI + Uvicorn + Pydantic v2** | Strict schema validation, idempotency key support, SSE/JSON chat endpoints |
| **AI Orchestration** | **LangGraph + LangChain (`langchain-openai`)** | Stateful tool-calling graph scoped per case/session, supports approval pauses (`POL-07`) and future multi-agent split (Req 2) |
| **LLM & Embeddings** | **OpenAI API** (`GPT-6 Luna` for chat via `.env` config, `text-embedding-3-small` for vectors) | Configured via `.env`; wrapped with a degraded-mode fallback when LLM is unreachable |
| **Fraud Scoring** | **Deterministic Rule Engine + `scikit-learn` (`LogisticRegression`)** | Produces score + explicit reason codes (`NEW_DEVICE`, `SHARED_DEVICE`, `VELOCITY`, `BIN_CLUSTER`); 100% independent of LLM |
| **Entity Graph / Ring Detection** | **NetworkX** | In-memory graph over `customer_id`, `merchant_id`, `card_token`/`bin`, `device_id`, `ip_token`, `subnet_token` (`SN-44B2`); exports nodes/edges for UI |
| **Offline OCR & PDF Parsing** | **RapidOCR (`rapidocr-onnxruntime`) + `Pillow` + `PyMuPDF` (`pymupdf`)** | Extracts selectable PDF text directly (`EV-0413.pdf`, `EV-0414.pdf`, `POL-07.pdf`) and OCRs images/scanned PDFs (`EV-0412.png`) at 300 DPI locally before masking |
| **Database & Token Vault** | **SQLite** (Python `sqlite3`, v3.50.4) | Single-file local persistence for operational tables, approval queue, audit logs, and an isolated token vault boundary |
| **Hybrid Search** | **SQLite FTS5 (BM25) + `sqlite-vec` (Cosine) + RRF** | All-in-SQLite keyword + vector search combined via Reciprocal Rank Fusion (`k=60`) with metadata & RBAC filters |
| **Frontend UI** | **React + TypeScript + Vite + ESLint + Tailwind CSS** | Custom chat panel (no `@assistant-ui/react`) + Case Queue, Ring Graph (`@xyflow/react` or SVG), Dispute Workbench, Approval Queue, Audit Log |
| **Testing & Code Quality** | `pytest`, `httpx`, `ruff`, ESLint | Unit, masking/leakage sink tests, negative access-control tests, and API integration tests |

---

## 2. Hybrid Search Design (All inside SQLite)

Hybrid search powers policy lookup, past-case similarity, and dispute evidence assembly with citations:

1. **Keyword Search (BM25):** **SQLite FTS5** virtual table (`docs_fts`) using SQLite's built-in `bm25()` ranking over masked document text and metadata tokens.
2. **Semantic Search (Cosine Similarity):** **SQLite + `sqlite-vec`** (`vec0` virtual table `docs_vec` with `distance_metric=cosine`) storing OpenAI embeddings (`text-embedding-3-small`, 1536 dims).
3. **Reciprocal Rank Fusion (RRF):** Merges top-$N$ keyword results and top-$N$ vector results into one ranking:
   $$\text{RRF}(d) = \sum_{r \in \{\text{bm25}, \text{vec}\}} \frac{1}{60 + \text{rank}_r(d)}$$
4. **Metadata & Access Filters:** Applied alongside/after candidate retrieval for `merchant_id`, `reason_code`, `payment_method`, `date_range`, `doc_type`, and **RBAC visibility** (restricted fraud notes are excluded unless caller is entitled).
5. **Degraded Fallback:** If vector search is unavailable (e.g., during failure simulation), retrieval automatically falls back to **SQLite FTS5 BM25** only and records a warning event.

### What Gets Embedded & Stored in Search vs. Excluded

| Source / Record | Embedded & Indexed? | Required Masking / Treatment Before Indexing |
| :--- | :--- | :--- |
| **Risk Policy Documents** (`POL-07`, etc.) | **Yes** | Public/internal rules (no PII); chunked by policy section |
| **Merchant Evidence** (`EV-0412` courier proof, `EV-0413` order, `EV-0414` support note) | **Yes (masked only)** | Names → consistent pseudonyms (`PS-3D70`, `PS-8E21`); addresses → `ADDR-7721`; phones → `PH-xxxx`; PAN → `TKN-xxxx` + BIN + last4; secrets (`sk_live_...`) **stripped & security event logged before indexing** |
| **Customer Complaints** (`EML`) | **Yes (masked + untrusted flag)** | Sender/email → `PS-8E21@pseudonym.invalid`; origin IP → `IP-8C12A0` / `SN-44B2`; PAN masked; tagged `untrusted_data=true` so prompt injections are never treated as instructions |
| **Case & Dispute Summaries** | **Yes (entity-graph summary only)** | Summarised ring/case facts & outcomes (token optimisation — no raw transaction dumps); restricted investigation notes tagged `restricted=true` |
| **Raw Transactions, Device Logs, CVV, Full PAN, Token Vault** | **Never** | Stored structured in SQLite tables (never embedded); CVV dropped at ingestion; Token Vault isolated from RAG and LLM tools |

---

## 3. Data Protection & Trust Boundaries

```text
[Raw Sources: CSV / JSONL / OCR / EML]
        │
        ▼  (Ingestion & Masking Pipeline — Trust Boundary 1)
   - Drop CVV immediately (never persisted)
   - PAN -> card_token + bin + last4
   - Names / Emails / Phones -> deterministic pseudonyms (PS-xxxx, PH-xxxx)
   - IPs -> ip_token + subnet_token (SN-xxxx)
   - Secret scanner (e.g. sk_live_...) -> strip + raise security audit event
        │
        ├──────────────────────────────┐
        ▼                              ▼
[Isolated Token Vault]       [Masked Operational DB + Hybrid Search]
(vault.db / restricted table;   (SQLite tables + FTS5 + sqlite-vec;
 audited UI unmask only;         all LangGraph tools, RAG, logs &
 NEVER exposed to LLM/RAG)       frontend read ONLY from here)
```

---

## 4. Key Tradeoffs

| Decision | Tradeoff Accepted | Why It Fits This POC |
| :--- | :--- | :--- |
| **LangGraph over plain LangChain / raw SDK** | Slightly higher setup vs. raw OpenAI SDK | Gives clean tool-calling, case-scoped checkpoint memory, human-approval interruption (`POL-07`), and easy expansion to Requirement 2 multi-agent flows |
| **Custom React Chat UI (no `@assistant-ui/react`)** | Writing our own lightweight chat thread & citation/approval cards | Avoids Vercel AI SDK stream-protocol friction with FastAPI and gives total control over citation chips, abstention banners, and approval buttons |
| **SQLite + FTS5 + `sqlite-vec` over Postgres + Qdrant** | Single-node local concurrency; requires `sqlite-vec` binary wheel on Windows | Zero external DB containers needed for Phase 1; keeps keyword, vector, operational state, and audit logs simple and portable (target prod architecture swaps to Postgres/pgvector or Qdrant) |
| **NetworkX over Neo4j** | In-memory only (rebuilt from SQLite on startup) | Instant ring detection (`R-03`) over `D-7F3A91` & `SN-44B2` with zero extra infra |
| **Rules + `LogisticRegression` over LLM scoring** | Needs feature engineering & labelled training rows | Guarantees sub-millisecond deterministic scoring with explicit reason codes and zero LLM dependency on the scoring path |
| **Offline RapidOCR + `PyMuPDF` over cloud/LLM OCR** | Pip-installed ONNX models, no system binary; handwritten signatures aren't transcribed | Keeps unmasked evidence (`EV-0412.png`, `EV-0414.pdf` with `sk_live_...`) 100% offline until masked; `pymupdf` avoids a separate Poppler install |

---

## 5. Planned Project Layout (`C:\Users\rgak2\Desktop\poc\aran-copilot`)

```text
aran-copilot/
├── .env                          # OpenAI API key & local config (never committed)
├── data/
│   ├── raw/                      # Connected synthetic scenario (before masking)
│   ├── masked/                   # Normalised & masked outputs (verification)
│   └── aranpay.db                # Operational SQLite + FTS5 + sqlite-vec (vault.db separate)
├── docs/
│   └── specs/
│       └── stack.md              # This file
├── backend/
│   ├── pyproject.toml
│   ├── app/
│   │   ├── main.py               # FastAPI app + endpoints
│   │   ├── config.py             # Settings & env loading
│   │   ├── security/             # Masking, token vault, secret scanner, RBAC, audit logger
│   │   ├── ingestion/            # CSV, JSONL, PDF/PNG (PyMuPDF + RapidOCR), EML, policy PDFs
│   │   ├── scoring/              # Rule engine + LogisticRegression + NetworkX ring detector
│   │   ├── search/               # SQLite FTS5 + sqlite-vec + RRF hybrid search
│   │   ├── copilot/              # LangGraph agent, tools, case memory, prompt-injection guard
│   │   └── approvals/            # Privileged action workflow (POL-07 dual approval + audit)
│   └── tests/
└── frontend/
    ├── package.json
    └── src/
        ├── components/           # Chat, Case Queue, Ring Graph, Dispute Workbench, Approval Queue
        └── api/                  # Typed FastAPI client
```
