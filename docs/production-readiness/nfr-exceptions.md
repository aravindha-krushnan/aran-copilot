# Non-Functional Requirement Exceptions

**Snapshot:** 2026-12-18, commit `d5e5496`

An **exception** means a non-functional requirement that production would need but the current build does not meet. Each exception states the current state, the reason it is accepted for now, and the follow-up. **Blocking** exceptions must be closed before any non-synthetic deployment. **Accepted** exceptions apply only to this proof of concept.

| ID | Area | Requirement | Current state | Severity | Follow-up |
| :-- | :--- | :--- | :--- | :--- | :--- |
| NFR-01 | Security: secrets | Signing and vault keys come from the deployment environment; startup fails without them | `auth_signing_secret` and `vault_hmac_key` default to known development strings in `backend/app/config.py`. `.env` sets neither. | **Blocking** | Remove the defaults. Fail startup when keys are missing or equal to a placeholder. Add to `.env.example`. See R-01. |
| NFR-02 | Performance and capacity | Defined latency and throughput targets, verified by load tests | No targets defined. No load tests. One measured OCR run: about 6.8 seconds for one PNG scan (`EV-0412.png`), on the development machine. The stack spec claims "sub-millisecond" scoring, which has not been measured. | **Blocking** for load-bearing release | Define SLOs per endpoint. Add a load harness. Remove or measure the sub-millisecond claim. |
| NFR-03 | Scalability | Horizontal or vertical scale path, with concurrent writers | Single-node SQLite; `BEGIN IMMEDIATE` serializes budget reservations; NetworkX graph rebuilt in memory on startup. | Accepted (POC) | Migration path in [ADR-0001](adr/0001-sqlite-single-node-store.md). |
| NFR-04 | Authentication and identity | Production identity provider with MFA and session expiry policy | Built-in demo principals and a development token flow. The UI is labelled "Demo Identity Switcher (Dev Auth)". | **Blocking** | Integrate an identity provider. Remove demo principals from non-dev builds. See R-02. |
| NFR-05 | Availability and recovery | Backup, restore, and tested recovery point and time objectives | No backup procedure. Data is local files. | **Blocking** | Define RPO and RTO. Script backups of `aranpay.db` and `vault.db` with encryption. Test a restore. |
| NFR-06 | Resilience | Drills for LLM outage, timeout, and DB rollback | Deterministic degraded copilot and BM25 fallback exist and are tested. Drills listed as remaining. | **Blocking** for production | Run the drills in `progress.md` §2 and record results. |
| NFR-07 | Observability | Structured logs, metrics, alerts, and dashboards | Append-only `audit_logs`, `ai_usage_logs`, and optional LangSmith traces. No metrics or alerting. | Accepted (POC) | Add metrics and alerts for gateway errors, budget exhaustion, and failed unmasks. |
| NFR-08 | Delivery | CI runs lint, tests, and security scans on every change | No CI configuration in the repository. Tests and lint are run manually. | **Blocking** | Add a pipeline running `pytest`, `ruff`, frontend lint and build, and a dependency scan. |
| NFR-09 | Privacy: external processing | Sensitive calls to external services are blocked or tokenised | Gateway checks inputs and outputs for leaks. Sensitive calls disable LangSmith tracing. Synthetic data only. | Accepted (POC) | Confirm the provider's data-processing terms before any real data is used. |
| NFR-10 | Transport security | TLS for all client traffic | Local HTTP only (`:8000`, `:5173`). No TLS termination. | **Blocking** | Terminate TLS at a reverse proxy. Restrict CORS origins to the deployed hostname. |
| NFR-11 | Frontend security | Session tokens not exposed to scripts beyond what is needed; CSP | Bearer token handled in the client. No CSP configured. | Accepted (POC) | Review token storage and add CSP before deployment. |
| NFR-12 | Data quality of OCR | Measured extraction accuracy on representative scans | One image tested end to end (`EV-0412.png`). Handwritten signature not transcribed. Scanned-PDF path not in the automated suite. | Accepted (POC) | Build a labelled scan set; add scanned-PDF tests; set an accuracy threshold. |
| NFR-13 | Model quality | Measured answer quality against a defined threshold | Golden set of 20 rows with four suites. No quantitative metric or threshold. `deepeval` declared but unused. | Accepted (POC) | Define metrics and thresholds, then wire them into CI. |
| NFR-14 | Maintainability | Lint and type checks enforced | Backend `ruff` passes on changed files; frontend `eslint` and `tsc` pass. Not enforced automatically. | Accepted (POC) | Enforce through CI (NFR-08). |
| NFR-15 | Cost control | Hard budget ceiling per period, alerts | Budget reservation and unknown-pricing block exist. Production limits are not chosen. | Accepted (POC) | Set limits per environment and alert on threshold. |

## Summary

- **Blocking:** NFR-01, 02, 04, 05, 06, 08, 10. These must close before any non-synthetic deployment.
- **Accepted for this phase:** NFR-03, 07, 09, 11, 12, 13, 14, 15.
