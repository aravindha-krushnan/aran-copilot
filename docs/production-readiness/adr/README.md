# Architecture Decision Records

Each ADR records one decision, the context that led to it, and what it costs. Status values: **Accepted**, **Superseded**, **Proposed**.

| ADR | Title | Status | Revisit when |
| :-- | :--- | :--- | :--- |
| [0001](0001-sqlite-single-node-store.md) | SQLite as the single-node operational store, FTS, and vector store | Accepted (POC) | Concurrent writers, data volume, or HA requirement appears |
| [0002](0002-rules-first-deterministic-scoring.md) | Rules-first deterministic fraud score; ML as diagnostic only | Accepted | Labelled outcome data is available for calibration |
| [0003](0003-local-ocr-rapidocr.md) | Local OCR with RapidOCR instead of Tesseract | Accepted (supersedes the Tesseract choice in `stack.md`) | Accuracy on real scans is below the threshold |
| [0004](0004-masking-before-persistence-and-vault.md) | Mask before persistence and indexing; isolate the token vault | Accepted | Any new data source or sink is added |
| [0005](0005-ai-gateway-budget-and-tracing-guard.md) | Single AI Gateway with budget reservation and tracing guard | Accepted | A second LLM provider is added |
| [0006](0006-pol07-dual-control-and-audited-unmask.md) | POL-07 dual control and audited unmask | Accepted | Policy thresholds change or identity provider is integrated |
| [0007](0007-in-memory-ring-graph.md) | NetworkX in-memory ring detection | Accepted (POC) | Graph exceeds memory or needs live updates |
