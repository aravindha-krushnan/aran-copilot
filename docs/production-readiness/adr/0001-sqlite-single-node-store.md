# ADR-0001: SQLite as the single-node operational store, FTS, and vector store

**Status:** Accepted (proof of concept)
**Date:** 2026-12-18 (recorded; decision made during Phase 1)

## Context

Phase 1 needs operational tables, an append-only audit log, keyword search, vector search, and an isolated token vault. It runs on one developer machine with synthetic data.

## Decision

Use one SQLite file for operational data, the audit log, FTS5 keyword search (`docs_fts`), and `sqlite-vec` cosine KNN (`docs_vec`). Keep the token vault in a separate file (`data/vault.db`).

## Consequences

- No database server, container, or extra service is needed to run the system.
- Keyword and vector search share one transaction boundary with the operational data.
- Append-only audit is enforced by `BEFORE UPDATE` and `BEFORE DELETE` triggers.
- Concurrent writers are serialized. Budget reservations use `BEGIN IMMEDIATE`.
- No replication, no point-in-time recovery, and no horizontal scale. Backups are a manual file copy until NFR-05 is met.
- `sqlite-vec` must be available as a wheel on each platform.

## Alternatives Considered

- **Postgres with pgvector.** Rejected for Phase 1 because it adds a server to run and secure. It is the planned production target.
- **Postgres with Qdrant.** Rejected for the same reason, and because it splits the data across two systems.

## Revisit When

Concurrent writers, data volume, or availability needs exceed one node. The migration path is Postgres with pgvector for the operational store and search, keeping the vault in its own store.
