# ADR-0004: Mask before persistence and indexing; isolate the token vault

**Status:** Accepted
**Date:** 2026-12-18 (recorded; decision made during Phase 1)

## Context

Raw sources contain PANs, CVVs, names, phone numbers, emails, IP addresses, UPI and wallet IDs, and a live secret (`sk_live_...`). The operational store, search index, LLM prompts, and logs must not contain clear values. Some workflows still need to reveal a value to an authorised analyst.

## Decision

- Masking runs at ingestion, before anything is written to `data/masked/`, the operational store, or the search index.
  - CVV and expiry are dropped.
  - PAN becomes a token with BIN and last four digits.
  - Names, emails, phones, addresses, IPs, and subnets become deterministic pseudonyms.
  - Secrets are replaced with `[REDACTED_SECRET]`, and a `SECRET_DETECTED` event is logged without the secret characters.
- Clear-to-token mappings are kept only in `data/vault.db`. The vault is never read by the LLM, the RAG path, or the operational store.
- `assert_no_leaks` runs over every written file and at every gateway call. It checks for clear values, raw PANs, CVVs, secret patterns, and raw contact data.
- Unmasking goes through the audited path in ADR-0006.

## Consequences

- Clear values exist only in the raw inputs and the vault file. Protecting those two is now the main confidentiality control.
- Consistent tokens let the analyst correlate records across sources. The same person in `EV-0412` and `EV-0413` maps to the same pseudonym.
- The leakage guard uses patterns. Unknown secret formats are not caught unless added.
- A new data source or sink must go through the same path, or it becomes a bypass (see ADR review trigger).

## Alternatives Considered

- **Mask at read time.** Rejected: clear data would sit in the operational store and index.
- **Encrypt fields instead of tokenising.** Rejected for Phase 1: encrypted values still need a key path into the LLM and search.

## Revisit When

A new data source, sink, or integration is added, or a real PCI scope assessment is started.
