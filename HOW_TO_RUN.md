# How to Run Aran Copilot

## Prerequisites

- Windows PowerShell
- Python 3.12 or newer
- Node.js 20 or newer
- RapidOCR installed via backend dependencies (no system OCR binary needed)
- An OpenAI API key in `aran-copilot/.env`

## Initial Setup

Run these commands from `C:\Users\rgak2\Desktop\poc\aran-copilot`.

### 1. Configure environment variables

```powershell
Copy-Item .env.example .env
```

Open `.env` and replace `your_openai_api_key_here` with a real OpenAI API key. The file is ignored by Git and must not be committed.

### 2. Set up and seed the backend

```powershell
cd backend
uv sync

.\.venv\Scripts\python.exe -m app.ingestion.pipeline
.\.venv\Scripts\python.exe -m app.store
.\.venv\Scripts\python.exe -m app.scoring
.\.venv\Scripts\python.exe -m app.search
```

If `uv` is not available, use the virtual environment and `pip` setup instead:

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

### 3. Set up the frontend

```powershell
cd C:\Users\rgak2\Desktop\poc\aran-copilot\frontend
npm install
```

## Start the Application

Start the backend and frontend in separate PowerShell terminals.

### Terminal 1: Backend

```powershell
cd C:\Users\rgak2\Desktop\poc\aran-copilot\backend
.\.venv\Scripts\uvicorn.exe app.main:app --reload --port 8000
```

Expected health endpoint:

```text
http://127.0.0.1:8000/api/health
```

### Terminal 2: Frontend

```powershell
cd C:\Users\rgak2\Desktop\poc\aran-copilot\frontend
npm run dev
```

Open:

```text
http://127.0.0.1:5173
```

The Vite frontend proxies `/api/*` requests to the backend at `http://127.0.0.1:8000`.

The backend starts a background ingestion poller with the default `app.main:app` entry point. It scans `data/raw/` and `data/masked/` immediately, then every 5 minutes by default. New raw input is masked and checked before it is loaded into SQLite; changed masked bundles are loaded directly. The worker records content fingerprints to avoid reloading unchanged data. Set `INGESTION_POLL_INTERVAL_SECONDS` and `INGESTION_STABILITY_SECONDS` in the repository-root `.env` to adjust the timing. Run one Uvicorn worker while this in-process poller is enabled.

## Test Commands

Run backend tests from `C:\Users\rgak2\Desktop\poc\aran-copilot\backend`:

```powershell
.\.venv\Scripts\python.exe -m pytest -v
```

Run the optional live DeepEval quality gate (loads `OPENAI_API_KEY` from the repository-root `.env`):

```powershell
.\.venv\Scripts\python.exe -m pytest -v -s tests\test_golden_eval.py::test_deepeval_copilot_quality_gate
```

This makes real Copilot and judge-model API calls. Set `DEEPEVAL_MODEL` to override the judge model; otherwise it uses `OPENAI_MODEL`.

Run the backend linter:

```powershell
.\.venv\Scripts\ruff.exe check .
```

Run frontend linting:

```powershell
cd C:\Users\rgak2\Desktop\poc\aran-copilot\frontend
npm run lint
```

Run a frontend production build:

```powershell
npm run build
```

## Try this complete workflow

Aran Copilot is a synthetic fraud and chargeback operations prototype. It does not process real payments or call a live card network.

### 1. Choose a demo identity

Open the **Demo Identity Switcher** and select an identity:

- Maya - Fraud Analyst
- Priya - Dispute Analyst
- Arjun - Fraud Lead
- Kavita - Compliance Officer
- Audit Viewer - Read-only
- Merchant Portal - M-20431

### 2. Investigate a case

Open **Cases**, select a case, and open the Copilot drawer. Example prompts:

- "Summarize the fraud signals for this case."
- "Which entities form the fraud ring?"
- "What evidence is missing?"
- "Which merchant is exposed?"
- "Run a full case review."

Use the ring graph and entity inspector to verify the Copilot's conclusions. Open citation links to inspect the supporting masked records.

### 3. Investigate a chargeback

Open **Disputes** and select `CB-77812`. Example prompts:

- "Evaluate whether this dispute is eligible for representment."
- "Check the POL-07 deadline."
- "Search for delivery proof and supporting documents."
- "Identify any policy or evidence problems."

The Hybrid Search box also supports queries such as:

- "delivery proof"
- "reason code 10.4"
- "POL-07 representment"
- "merchant payout risk"
- "customer complaint"

### 4. Submit a protected action

As Maya or Priya, open a dispute and propose an action:

- `submit_representment`
- `accept_chargeback`
- `hold_merchant_payout`
- `release_merchant_payout`

Example:

> Hold payout for M-20431 because the linked transaction appears in the fraud ring and additional evidence is required.

A proposal does not execute immediately. It appears in the **Approvals** queue.

### 5. Approve the action

Switch identities and complete the approval lifecycle:

1. Fraud Lead signs off for ring-linked representment.
2. Compliance Officer gives a distinct second approval.
3. The approved action is executed in the simulator.
4. Use verification or reversal if needed.

The system prevents the same user from supplying both approvals.

### 6. Review audit and security activity

Open **Approvals** or **Security** to inspect:

- Proposal, approval, rejection, execution, verification, and reversal events
- Approved and unapproved action history
- Policy violations
- Audited unmask operations
- AI usage and cost data
- Restricted access attempts

### Merchant view

Switch to **Merchant Portal (M-20431)** to view only the M-20431 merchant profile, its own disputes, chargeback rate, and payout-hold status. Internal fraud rings and other merchant accounts are outside its scope.

## What "degraded fallback" means

Degraded fallback is a safe backup mode for the Copilot. It activates when the normal OpenAI/LangGraph response cannot run, for example because:

- The LLM provider is unavailable.
- The API key is missing or invalid.
- The AI Gateway budget is exceeded.
- A provider or network error occurs.

When fallback runs, Aran Copilot sets `degraded_mode: true` and:

- Uses local data and deterministic rules instead of an LLM narrative.
- Returns available fraud, ring, dispute, merchant, and document information.
- Returns citations for data actually retrieved.
- Reports missing evidence.
- Adds a warning explaining that the LLM was unavailable.
- Records a `COPILOT_DEGRADED_FALLBACK` audit event.

Fallback does **not** mean that OpenAI succeeded or that the Copilot is fabricating a normal AI answer. It is a lower-confidence, rules-based response. The UI may mark an answer as abstained when evidence is missing.

To return to normal Copilot processing:

1. Verify `OPENAI_API_KEY` in `aran-copilot/.env`.
2. Verify the configured model and embedding model are valid.
3. Restart the backend.
4. Check that the AI daily/session budget has not been exceeded.
5. Ask the Copilot again.
