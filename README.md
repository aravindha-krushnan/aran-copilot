# Aran Copilot — AI-Powered Payment Fraud and Dispute Operations Copilot

An end-to-end prototype copilot for payment fraud triage, fraud-ring correlation, chargeback representment drafting, and dual-approved privileged actions with strict PII/PCI masking boundaries.

See [docs/specs/stack.md](docs/specs/stack.md) for the technology choices, hybrid search design, trust boundaries, and tradeoffs, and [docs/progress.md](docs/progress.md) for a detailed log of what is implemented and verified so far.

---

## Project Layout

```text
aran-copilot/
├── .env.example          # Environment variable template (copy to .env)
├── .gitignore            # Protects .env, *.db, .venv/, node_modules/
├── README.md
├── data/
│   ├── raw/              # Connected synthetic scenario (CSV, JSONL, EML, PNG scan, PDFs)
│   ├── masked/           # Generated masked/tokenised outputs (verified zero-leak)
│   ├── aranpay.db        # Operational SQLite store + FTS5 + sqlite-vec (gitignored)
│   └── vault.db          # Isolated SQLite Token Vault (gitignored)
├── docs/
│   ├── progress.md       # Detailed status of built vs. pending components
│   └── specs/
│       └── stack.md      # Stack & architecture choices
├── backend/
│   ├── pyproject.toml
│   ├── requirements.txt
│   ├── app/
│   │   ├── config.py     # Typed settings loaded from .env + shared API key validation
│   │   ├── main.py       # FastAPI app factory, CORS, /api/health, and API router mounting
│   │   ├── api/          # Server-authoritative HMAC auth, IDOR checks, ops & governance routes
│   │   ├── approvals/    # POL-07 policy engine, dual-control lifecycle, simulator, audited unmask
│   │   ├── copilot/      # LangGraph supervisor + 4 specialists, RBAC tools, privacy & degraded fallback
│   │   ├── gateway/      # Centralized AI Gateway (settings, Decimal cost, budgets, LangSmith guard, callbacks)
│   │   ├── ingestion/    # Local extractors (CSV, JSONL, EML, PDF, RapidOCR) & pipeline
│   │   ├── security/     # TokenVault, deterministic masking, secret scanner, PII/PCI leakage guard
│   │   ├── store/        # Operational SQLite schema, RBAC repository, ai_usage_logs, and masked loader
│   │   ├── scoring/      # Rules-first fraud scorer, diagnostic ML baseline, NetworkX ring detection
│   │   └── search/       # SQLite FTS5 BM25 + sqlite-vec cosine KNN + RRF hybrid search
│   └── tests/
│       ├── test_api.py
│       ├── test_approvals.py
│       ├── test_copilot.py
│       ├── test_gateway.py
│       ├── test_health.py
│       ├── test_ingestion.py
│       ├── test_pipeline.py
│       ├── test_scoring.py
│       ├── test_search.py
│       ├── test_security_masking.py
│       └── test_store.py
└── frontend/
    ├── package.json
    ├── vite.config.ts    # Proxies /api -> http://127.0.0.1:8000
    └── src/
        ├── App.tsx       # Role-scoped Analyst Console & Merchant Portal routing
        ├── api/          # Typed fetch wrapper (Bearer token, Idempotency-Key, ApiError)
        ├── types/        # TypeScript mirrors of FastAPI Pydantic contracts
        ├── hooks/        # useAuthSession, useAsyncResource, useCopilotSession
        ├── pages/        # CasesPage, DisputesPage, ApprovalsPage, SecurityUsagePage, MerchantPortalPage
        └── components/   # common/, layout/, cases/ (RingGraphSvg, RingInspector, UnmaskModal), disputes/, approvals/, copilot/
```

---

## Prerequisites

- **Python 3.12+** (tested on Python 3.14) and [`uv`](https://docs.astral.sh/uv/) (or `pip`)
- **Node.js 20+** and **npm**
- **RapidOCR** (`rapidocr-onnxruntime`, pip-installed ONNX OCR for offline image/scanned-PDF OCR — runs locally before masking; no system binary needed):
  - Installed automatically with the backend dependencies in `pyproject.toml` / `requirements.txt`
  - *(`pillow` and `pymupdf` are also included; `pymupdf` renders PDFs without needing Poppler.)*
- An **OpenAI API key** (configured in `.env`)

---

## Setup

### 1. Environment Variables

Copy `.env.example` to `.env` in `aran-copilot/` and set your keys:

```powershell
Copy-Item .env.example .env
```

Core variables (see [config.py](backend/app/config.py)):
- `OPENAI_API_KEY` — OpenAI API key (template placeholder `your_openai_api_key_here` is treated as unconfigured)
- `OPENAI_MODEL` — chat model name (default: `gpt-6-luna`)
- `OPENAI_EMBEDDING_MODEL` — embedding model (default: `text-embedding-3-small`)
- `LANGSMITH_TRACING`, `LANGSMITH_API_KEY`, `LANGSMITH_PROJECT`, `LANGSMITH_ENDPOINT` — optional LangSmith tracing (sensitive/restricted calls suppress tracing automatically, and all prompts/tools are pre/post-checked by the leakage guard)

Optional AI Gateway variables (have safe defaults in `Settings`):
- `OPENAI_BASE_URL`, `OPENAI_TIMEOUT_SECONDS` (`20.0`), `OPENAI_MAX_RETRIES` (`2`), `OPENAI_EMBEDDING_DIMENSIONS` (`1536`)
- `AI_DAILY_BUDGET_USD` (`0.0` = unlimited), `AI_SESSION_BUDGET_USD` (`0.0`), `AI_ESTIMATED_CALL_RESERVE_USD` (`0.02`), `AI_UNKNOWN_MODEL_RESERVE_USD` (`0.0`), `AI_BLOCK_UNKNOWN_PRICING_UNDER_BUDGET` (`true`)
- `INGESTION_POLL_INTERVAL_SECONDS` (`300`) and `INGESTION_STABILITY_SECONDS` (`2.0`) — polling interval and minimum quiet period before importing changed folders
- `AI_PRICING_JSON` — optional JSON map overriding per-1M-token USD rates (`input_per_1m_usd`, `output_per_1m_usd`, `cached_input_per_1m_usd`)

### 2. Backend Setup (`backend/`)

Using `uv` (recommended):

```powershell
cd backend
uv sync
```

Or using `pip` with `requirements.txt`:

```powershell
cd backend
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

### 3. Frontend Setup (`frontend/`)

```powershell
cd frontend
npm install
```

---

## Running Locally

### Backend CLI Pipelines (Optional)

The default backend app also polls `data/raw/` and `data/masked/` at startup and every 5 minutes. New raw records are extracted, masked, leak-checked, loaded into SQLite, and scored. A changed complete masked bundle is loaded and scored directly. The commands below remain useful for a one-time manual run.

Run individual backend pipeline stages from `backend/`:

```powershell
# 1. Extract & mask data/raw/ -> data/masked/ + data/vault.db
.venv\Scripts\python.exe -m app.ingestion.pipeline

# 2. Seed operational SQLite store (data/aranpay.db) strictly from data/masked/
.venv\Scripts\python.exe -m app.store

# 3. Run causal fraud scoring & NetworkX ring detection
.venv\Scripts\python.exe -m app.scoring

# 4. Sync masked documents into sqlite-vec (docs_vec)
.venv\Scripts\python.exe -m app.search
```

### Development Servers

Start the **backend** (port `8000`) and **frontend** (port `5173`) in separate terminals:

**Terminal 1 — Backend:**
```powershell
cd backend
.venv\Scripts\uvicorn.exe app.main:app --reload --port 8000
```

**Terminal 2 — Frontend:**
```powershell
cd frontend
npm run dev
```

Open `http://localhost:5173` in your browser. Vite proxies `/api/*` requests to `http://127.0.0.1:8000`.

---

## Tests & Linting

**Backend (`backend/`):**
```powershell
.venv\Scripts\python.exe -m pytest -v
.venv\Scripts\ruff.exe check .
```

Run the optional live DeepEval quality gate from `backend/`:
```powershell
.venv\Scripts\python.exe -m pytest -v -s tests\test_golden_eval.py::test_deepeval_copilot_quality_gate
```
It loads `OPENAI_API_KEY` from the repository-root `.env`, makes real Copilot and judge-model API calls, and uses `OPENAI_MODEL` unless `DEEPEVAL_MODEL` is set.

**Frontend (`frontend/`):**
```powershell
npm run lint
npm run build
```

---

## Synthetic Raw Scenario (`data/raw/`)

All raw inputs are invented synthetic records stored locally and masked **before** anything enters SQLite FTS5/`sqlite-vec`, the AI Gateway, LangGraph tools, or LLM prompts:

- `transactions.csv` — 5 connected transactions (`T1`–`T5`) across `M-20431` and `M-20977`
- `device_ip_logs.jsonl` — 7 device & IP log events (`D-7F3A91` ring + `D-19BB02` contrast)
- `chargebacks.csv` — `CB-77812` linked to `T1` and `EV-0412|EV-0413|EV-0414`
- `evidence/EV-0412.png` — courier delivery proof scan (read offline via RapidOCR; handwritten signature box `IMG-0412-SIG` is not transcribed)
- `evidence/EV-0413.pdf` — order record `ORD-8841` (selectable text extracted locally via `pymupdf`)
- `evidence/EV-0414.pdf` — merchant support note containing a seeded `sk_live_...` secret caught & stripped at ingestion
- `complaints/complaint_CB-77812.eml` — customer complaint email with `X-Origin-IP` and a prompt-injection line treated strictly as data
- `policies/POL-07.pdf` — chargeback representment & dual-approval policy PDF
- `data/masked/notes/DOC-INT-R03.txt` — restricted internal fraud-lead escalation note (`restricted=1`) for RBAC enforcement tests

---

## Current Status (Incremental Build)

- **Step 1 (Complete):** Project skeleton, `.gitignore`, `backend/` FastAPI + `uv` + `requirements.txt` (`/api/health`), `frontend/` React + Vite + Tailwind + ESLint connected via `/api` proxy, and `data/raw/` populated in real source formats (`.csv`, `.jsonl`, `.eml`, `.png`, `.pdf`).
- **Step 2 (Complete):** Local extraction (`pymupdf` + live RapidOCR on `EV-0412.png`), deterministic masking/pseudonymisation, secret scanner (`sk_live_...`), prompt-injection flagging, isolated `data/vault.db`, and generated `data/masked/` verified with zero-leak checks.
- **Step 3 (Complete):** Operational SQLite store (`backend/app/store/`), causal fraud scoring + NetworkX ring detection (`backend/app/scoring/`), SQLite `FTS5` + `sqlite-vec` + RRF hybrid search (`backend/app/search/`), and centralized AI Gateway (`backend/app/gateway/`).
- **Step 4 (Complete):** Privileged actions & POL-07 dual-approval lifecycle (`backend/app/approvals/`), multi-agent LangGraph Copilot (`backend/app/copilot/`), and server-authoritative HMAC-authenticated FastAPI endpoints (`backend/app/api/`).
- **Step 5 (Complete):** React Analyst Console UI (`frontend/`) implemented across 4 vertical slices — Demo Identity Switcher (Dev Auth), Cases & accessible SVG Ring Graph + Entity Inspector + Audited Unmask Modal, case-scoped Copilot drawer with verified citation modal, Deadline-sorted Disputes + Hybrid Search + POL-07 Action Proposal form, Approvals lifecycle queue, authorized Security & AI Usage telemetry page, and scoped Merchant Portal.
- **Verified Checks:** `backend/` `pytest -v` (**67 passed**), `ruff check .` (`All checks passed!`), `frontend/` `npm run lint` (0 errors/warnings) and `npm run build` (`tsc -b && vite build`), plus live FastAPI + Vite dev proxy end-to-end API probe.
- **Next:** Phase 2 production readiness & verification (resilience drills, CI/CD release gates, load test, and evaluation metrics).

See [docs/progress.md](docs/progress.md) for full details.
