# ADR-0006: POL-07 dual control and audited unmask

**Status:** Accepted
**Date:** 2026-12-18 (recorded; decision made during Phase 1)

## Context

A chargeback representment changes money movement, so it needs controls beyond the copilot's recommendation. POL-07 requires: an unexpired deadline; signed delivery proof verified by a human; fraud-lead sign-off when ring signals exist; and a second approver above 20,000 INR. Analysts also sometimes need to see a masked value, which must be recorded.

## Decision

- The copilot can propose an action. It cannot approve, execute, or unmask.
- The policy engine checks the POL-07 gates before any action is approved.
- No actor may approve or sign off a proposal they requested, signed off, or previously approved (`SelfApprovalError`).
- Execution runs in a simulator with a recheck of the policy at execution time. A failure rolls back the whole action.
- Proposals accept an `Idempotency-Key`. A key reused with a different payload is rejected.
- Unmasking requires `fraud_lead` or `compliance_officer`, a non-empty reason, and writes an immutable `UNMASK_APPROVED` or `UNMASK_DENIED` event.
- Roles come from the server-side principal registry. Request bodies cannot set identity.

## Consequences

- Every privileged step is recorded in `audit_logs` (append-only).
- The approval path is slower, by design. It needs a second person for large amounts.
- Thresholds (20,000 INR, the deadline rule) are hard-coded for this scenario and need configuration before reuse.
- Identity is only as strong as the principal registry. Demo principals do not meet this bar (R-02, NFR-04).
- The UI clears unmasked values after 15 seconds, which is a display control, not a security boundary.

## Alternatives Considered

- **Let the copilot execute actions directly.** Rejected: no human control over money movement.
- **Single approver for all amounts.** Rejected: does not meet the POL-07 dual-control requirement.

## Revisit When

POL-07 changes, or the identity provider is integrated (NFR-04). Role names and principal records then need to come from the provider, not the local registry.
