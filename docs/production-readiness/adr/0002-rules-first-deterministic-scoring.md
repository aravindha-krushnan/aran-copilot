# ADR-0002: Rules-first deterministic fraud score; ML as diagnostic only

**Status:** Accepted
**Date:** 2026-12-18 (recorded; decision made during Phase 1)

## Context

The system must explain each fraud score with reason codes, and the score must not depend on an LLM. The available data is a small synthetic set with no calibrated labels.

## Decision

- `fraud_score` is the deterministic rule score. Reason codes: `NEW_DEVICE`, `SHARED_DEVICE`, `VELOCITY`, `BIN_CLUSTER`, `UPI_PAYEE_ADD`, and others.
- A `LogisticRegression` baseline, with a pure-NumPy fallback, is stored as `ml_baseline_score` with `ml_calibrated=False`. It is for diagnostics only.
- Scoring and ring detection ignore ground-truth fields (`gt_fraud`, `gt_ring_id`) and use only causal, event-time windows.

## Consequences

- Every score has explicit reasons that an analyst can read.
- The scoring path does not depend on the LLM or the network.
- Rule thresholds are hand-set and not validated on labelled outcomes. Accuracy is unknown on real data (R-05).
- The ML baseline is visible in the API but must not drive decisions. The UI and API label it as uncalibrated.

## Alternatives Considered

- **Fitted model as the primary score.** Rejected: no calibrated labels, and reasons would be harder to explain.
- **LLM scoring.** Rejected: not deterministic, and adds cost and a privacy surface.

## Revisit When

Labelled outcome data is available. Then calibrate the model, measure precision and recall, and decide whether it can take over from the rules.
