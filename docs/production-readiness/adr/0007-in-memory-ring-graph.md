# ADR-0007: NetworkX in-memory ring detection

**Status:** Accepted (proof of concept)
**Date:** 2026-12-18 (recorded; decision made during Phase 1)

## Context

Fraud rings are groups of customers, devices, subnets, and payment instruments that share transactions. The graph for the Phase 1 data is small: 18 transactions and 24 device logs.

## Decision

Build the entity graph with NetworkX in memory, rebuilt from SQLite at startup. Ring membership comes from transaction hubs (device, subnet, payment instrument). Login-only device logs appear in the display graph but do not join rings.

## Consequences

- No graph database to run.
- Ring results are reproducible from the stored data.
- The graph must fit in memory and is rebuilt on restart. Live updates are not supported.
- Scale has not been tested beyond the synthetic set (NFR-02).

## Alternatives Considered

- **Neo4j.** Rejected for Phase 1: an extra service for a small graph.
- **Recursive SQL over the relationship tables.** Not evaluated in detail for Phase 1.

## Revisit When

The graph exceeds available memory, needs incremental updates, or ring queries exceed the latency target.
