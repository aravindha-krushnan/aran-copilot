# ADR-0005: Single AI Gateway with budget reservation and tracing guard

**Status:** Accepted
**Date:** 2026-12-18 (recorded; decision made during Phase 1)

## Context

Several components call the LLM and embedding APIs: the copilot, search, and embedding sync. Costs, leakage checks, and tracing settings must apply to all of them consistently.

## Decision

All calls to OpenAI go through `AIGateway` in `backend/app/gateway/`.

- Settings lookup, chat model construction, and embedding calls happen in one place.
- Inputs and outputs are checked with `assert_no_leaks` before and after each call. Provider errors are translated to sanitized messages.
- Budget is reserved before each call, with `BEGIN IMMEDIATE` in SQLite. The reservation is reconciled with actual usage, or released on error. Unknown model pricing blocks the call when a budget is active.
- `invocation_id` and `run_id` deduplicate usage across retries and callbacks.
- `tracing_guard(sensitive=True)` turns LangSmith tracing off for sensitive calls, even when `LANGSMITH_TRACING=true`.
- Usage summaries and logs are restricted to `fraud_lead` and `compliance_officer`.

## Consequences

- One place to audit provider traffic and cost.
- Budget exhaustion produces a degraded or BM25-only response, not a failure.
- Any code that calls the provider directly bypasses these controls. Enforcement currently depends on review (R-09).
- Pricing values in `pricing.py` are maintained by hand and can drift from the provider's published prices.

## Alternatives Considered

- **Each component calls the SDK directly.** Rejected: leaks and cost controls would have to be repeated in each place.
- **Third-party gateway product.** Not evaluated for Phase 1. Would add a service and a data-processing agreement.

## Revisit When

A second LLM provider is added, or a direct provider call is found outside the gateway.
