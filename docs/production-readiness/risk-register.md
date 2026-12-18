# Risk Register

**Snapshot:** 2026-12-18, commit `d5e5496`

**Rating:** likelihood × impact, each scored Low / Medium / High / Critical.
**Owner:** not yet assigned for any risk. Assignment is a required next step.

| ID | Risk | Likelihood | Impact | Rating | Current controls | Mitigation required | Status |
| :-- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| R-01 | Session tokens and vault tokens are forgeable or derivable because the app falls back to public development keys (`aranpay-dev-session-secret`, `aranpay-dev-vault-key`) when the environment does not set them. `.env` sets neither. | High | Critical | **Critical** | Keys are `SecretStr`. None in code. | Remove defaults. Require keys at startup. Rotate any key that has ever been used outside development. | Open |
| R-02 | Built-in demo principals and the Demo Identity Switcher reach a non-dev environment, letting any caller assume a privileged role. | Medium | Critical | **High** | Principals are server-side. Role checks on every route. | Remove demo principals from non-dev builds. Integrate an identity provider. | Open |
| R-03 | Operational data and vault are single-node SQLite files. Loss of the disk loses all data; concurrent load may cause contention. | Medium | High | **High** | `BEGIN IMMEDIATE` for budget. Append-only audit triggers. | Backups (NFR-05). Migration plan (ADR-0001). | Open |
| R-04 | No CI. A regression in masking, RBAC or POL-07 can be merged unnoticed. | High | High | **High** | 72 backend tests run manually. | Add CI with blocking gates (NFR-08). | Open |
| R-05 | Synthetic dataset does not reflect real fraud patterns; rules and ring thresholds may not generalise. | High | High | **High** | Labels and ground truth kept out of scoring. | Pilot on anonymised historical data with a measured precision and recall target. | Open |
| R-06 | OCR misreads amounts, names or identifiers on real scans, producing wrong evidence. | Medium | High | **High** | Extracted text is masked before use. Handwriting is not transcribed. | Labelled scan set; accuracy threshold; human review of OCR evidence before representment. | Open |
| R-07 | Scanned-PDF OCR path regresses without a test. | Medium | Medium | **Medium** | Manual check on 2026-12-18. | Add an image-only PDF fixture to the suite. | Open |
| R-08 | Prompt injection through complaints or evidence changes copilot behaviour or triggers unsafe actions. | Medium | High | **High** | `untrusted_data` tagging; injection flagging; citation verification; POL-07 gates on actions; golden-eval safety suite. | Red-team the copilot. Keep privileged actions behind human approval only. | Partly mitigated |
| R-09 | Sensitive data reaches LangSmith or the LLM provider if tracing is misconfigured or a new call path skips the gateway. | Low | High | **High** | Gateway choke point; tracing guard; leak assertions. | Enforce by code review and a test that fails on direct provider calls outside the gateway. | Partly mitigated |
| R-10 | `deepeval` is declared as a dev dependency but unused. It adds attack surface and maintenance cost with no evaluation in place. | Medium | Low | **Low** | None. | Either wire it into the golden evaluation with thresholds or remove it. | Open |
| R-11 | Uncalibrated ML baseline is mistaken for a decision signal. | Low | Medium | **Low** | Exposed as `ml_calibrated=False` diagnostic only. | Keep out of decision paths; label in UI. | Mitigated |
| R-12 | Budget limits are not set per environment, so cost can exceed expectations. | Medium | Medium | **Medium** | Reservation, unknown-pricing block, usage summaries (RBAC-restricted). | Set limits and alerts (NFR-15). | Open |
| R-13 | Restricted-document access depends on the `restricted` flag set at seeding; a mis-tagged document is exposed. | Low | High | **Medium** | Filters in repository and search; `ACCESS_DENIED` logged. | Add a seed-time check that restricted classification comes from a reviewed source. | Open |
| R-14 | Documentation drift. Tesseract references were removed on 2026-12-18; other documents may fall out of sync. | Medium | Low | **Low** | Docs updated for RapidOCR. | Review this pack at each release. | Mitigated |
| R-15 | No resilience drills performed; behaviour under LLM or DB failure is partly untested in production conditions. | Medium | Medium | **Medium** | Degraded copilot and BM25 fallback are unit-tested. | Run the drills (NFR-06). | Open |

## Closed or Reduced Since Previous Snapshot

- **Tesseract system dependency removed.** Replaced by RapidOCR, a pip-installed package. Removes the install step and the `PATH` dependency on each machine.
