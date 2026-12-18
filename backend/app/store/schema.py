"""SQLite DDL for AranPay's operational database (aranpay.db)."""

import sqlite3

OPERATIONAL_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS transactions (
    txn_id TEXT PRIMARY KEY,
    timestamp_utc TEXT NOT NULL,
    amount_inr REAL NOT NULL,
    currency TEXT NOT NULL DEFAULT 'INR',
    payment_method TEXT NOT NULL CHECK (
        payment_method IN ('card', 'upi', 'wallet', 'netbanking')
    ),
    card_token TEXT NOT NULL DEFAULT '',
    bin TEXT NOT NULL DEFAULT '',
    last4 TEXT NOT NULL DEFAULT '',
    payment_token TEXT NOT NULL DEFAULT '',
    customer_id TEXT NOT NULL,
    customer_token TEXT NOT NULL,
    merchant_id TEXT NOT NULL,
    device_id TEXT NOT NULL DEFAULT '',
    ip_token TEXT NOT NULL DEFAULT '',
    subnet_token TEXT NOT NULL DEFAULT '',
    fraud_score REAL,
    reason_codes_json TEXT NOT NULL DEFAULT '[]',
    gt_fraud INTEGER NOT NULL DEFAULT 0 CHECK (gt_fraud IN (0, 1)),
    gt_ring_id TEXT NOT NULL DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_transactions_merchant ON transactions(merchant_id);
CREATE INDEX IF NOT EXISTS idx_transactions_device ON transactions(device_id);
CREATE INDEX IF NOT EXISTS idx_transactions_subnet ON transactions(subnet_token);
CREATE INDEX IF NOT EXISTS idx_transactions_customer ON transactions(customer_id);

CREATE TABLE IF NOT EXISTS device_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    device_id TEXT NOT NULL,
    fingerprint TEXT NOT NULL DEFAULT '',
    ip_token TEXT NOT NULL,
    subnet_token TEXT NOT NULL,
    event TEXT NOT NULL,
    customer_id TEXT NOT NULL,
    txn_id TEXT NOT NULL DEFAULT ''
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_device_logs_natural
    ON device_logs(ts, device_id, event, customer_id, txn_id);
CREATE INDEX IF NOT EXISTS idx_device_logs_device ON device_logs(device_id);
CREATE INDEX IF NOT EXISTS idx_device_logs_subnet ON device_logs(subnet_token);
CREATE INDEX IF NOT EXISTS idx_device_logs_customer ON device_logs(customer_id);
CREATE INDEX IF NOT EXISTS idx_device_logs_txn ON device_logs(txn_id);

CREATE TABLE IF NOT EXISTS chargebacks (
    dispute_id TEXT PRIMARY KEY,
    txn_id TEXT NOT NULL REFERENCES transactions(txn_id),
    network TEXT NOT NULL,
    card_token TEXT NOT NULL DEFAULT '',
    bin TEXT NOT NULL DEFAULT '',
    last4 TEXT NOT NULL DEFAULT '',
    cardholder_token TEXT NOT NULL DEFAULT '',
    reason_code TEXT NOT NULL,
    reason_desc TEXT NOT NULL,
    amount_inr REAL NOT NULL,
    currency TEXT NOT NULL DEFAULT 'INR',
    received_at TEXT NOT NULL,
    due_at TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'open',
    outcome TEXT NOT NULL DEFAULT '' CHECK (outcome IN ('', 'won', 'lost')),
    evidence_refs_json TEXT NOT NULL DEFAULT '[]'
);

CREATE INDEX IF NOT EXISTS idx_chargebacks_txn ON chargebacks(txn_id);

CREATE TABLE IF NOT EXISTS merchant_profiles (
    merchant_id TEXT PRIMARY KEY,
    display_name TEXT NOT NULL,
    category TEXT NOT NULL,
    risk_tier TEXT NOT NULL CHECK (risk_tier IN ('low', 'medium', 'high')),
    chargeback_rate_pct REAL NOT NULL DEFAULT 0.0,
    payout_hold_active INTEGER NOT NULL DEFAULT 0 CHECK (payout_hold_active IN (0, 1)),
    notes TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS cases (
    case_id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    case_type TEXT NOT NULL CHECK (case_type IN ('fraud_ring', 'chargeback', 'mixed')),
    ring_id TEXT NOT NULL DEFAULT '',
    primary_txn_id TEXT NOT NULL DEFAULT '',
    dispute_id TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'open',
    risk_score REAL,
    summary TEXT NOT NULL DEFAULT '',
    restricted INTEGER NOT NULL DEFAULT 0 CHECK (restricted IN (0, 1)),
    origin TEXT NOT NULL DEFAULT 'operational' CHECK (
        origin IN ('operational', 'ground_truth_seed')
    ),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS case_transactions (
    case_id TEXT NOT NULL REFERENCES cases(case_id) ON DELETE CASCADE,
    txn_id TEXT NOT NULL REFERENCES transactions(txn_id) ON DELETE CASCADE,
    role_in_case TEXT NOT NULL DEFAULT 'ring_member',
    PRIMARY KEY (case_id, txn_id)
);

CREATE TABLE IF NOT EXISTS case_entities (
    case_id TEXT NOT NULL REFERENCES cases(case_id) ON DELETE CASCADE,
    entity_type TEXT NOT NULL CHECK (
        entity_type IN (
            'customer',
            'card',
            'upi',
            'wallet',
            'device',
            'ip',
            'subnet',
            'merchant',
            'dispute'
        )
    ),
    entity_id TEXT NOT NULL,
    label TEXT NOT NULL DEFAULT '',
    risk_flag INTEGER NOT NULL DEFAULT 0 CHECK (risk_flag IN (0, 1)),
    PRIMARY KEY (case_id, entity_type, entity_id)
);

CREATE INDEX IF NOT EXISTS idx_case_entities_lookup
    ON case_entities(entity_type, entity_id);

CREATE TABLE IF NOT EXISTS case_relationships (
    case_id TEXT NOT NULL REFERENCES cases(case_id) ON DELETE CASCADE,
    src_type TEXT NOT NULL,
    src_id TEXT NOT NULL,
    relation TEXT NOT NULL,
    dst_type TEXT NOT NULL,
    dst_id TEXT NOT NULL,
    weight REAL NOT NULL DEFAULT 1.0,
    evidence TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (case_id, src_type, src_id, relation, dst_type, dst_id)
);

CREATE TABLE IF NOT EXISTS documents (
    doc_id TEXT PRIMARY KEY,
    doc_type TEXT NOT NULL CHECK (
        doc_type IN ('evidence', 'complaint', 'policy', 'internal_note', 'case_summary')
    ),
    title TEXT NOT NULL DEFAULT '',
    source_path TEXT NOT NULL,
    extraction_method TEXT NOT NULL CHECK (
        extraction_method IN ('pdf_text', 'ocr', 'eml', 'text', 'system')
    ),
    text TEXT NOT NULL,
    merchant_id TEXT NOT NULL DEFAULT '',
    reason_code TEXT NOT NULL DEFAULT '',
    payment_method TEXT NOT NULL DEFAULT '',
    doc_date TEXT NOT NULL DEFAULT '',
    case_id TEXT NOT NULL DEFAULT '',
    untrusted_data INTEGER NOT NULL DEFAULT 1 CHECK (untrusted_data IN (0, 1)),
    restricted INTEGER NOT NULL DEFAULT 0 CHECK (restricted IN (0, 1)),
    metadata_json TEXT NOT NULL DEFAULT '{}'
);

CREATE INDEX IF NOT EXISTS idx_documents_case ON documents(case_id);
CREATE INDEX IF NOT EXISTS idx_documents_filters
    ON documents(doc_type, merchant_id, reason_code, payment_method, restricted);

CREATE VIRTUAL TABLE IF NOT EXISTS docs_fts USING fts5(
    doc_id UNINDEXED,
    doc_type,
    title,
    text,
    content='documents',
    content_rowid='rowid',
    tokenize='porter unicode61'
);

CREATE TRIGGER IF NOT EXISTS documents_ai AFTER INSERT ON documents BEGIN
    INSERT INTO docs_fts(rowid, doc_id, doc_type, title, text)
    VALUES (new.rowid, new.doc_id, new.doc_type, new.title, new.text);
END;

CREATE TRIGGER IF NOT EXISTS documents_ad AFTER DELETE ON documents BEGIN
    INSERT INTO docs_fts(docs_fts, rowid, doc_id, doc_type, title, text)
    VALUES ('delete', old.rowid, old.doc_id, old.doc_type, old.title, old.text);
END;

CREATE TRIGGER IF NOT EXISTS documents_au AFTER UPDATE ON documents BEGIN
    INSERT INTO docs_fts(docs_fts, rowid, doc_id, doc_type, title, text)
    VALUES ('delete', old.rowid, old.doc_id, old.doc_type, old.title, old.text);
    INSERT INTO docs_fts(rowid, doc_id, doc_type, title, text)
    VALUES (new.rowid, new.doc_id, new.doc_type, new.title, new.text);
END;

CREATE TABLE IF NOT EXISTS approvals (
    approval_id TEXT PRIMARY KEY,
    action_id TEXT NOT NULL DEFAULT '',
    case_id TEXT NOT NULL DEFAULT '',
    dispute_id TEXT NOT NULL DEFAULT '',
    target TEXT NOT NULL DEFAULT '',
    action_type TEXT NOT NULL,
    amount TEXT NOT NULL DEFAULT '0.00',
    amount_inr REAL NOT NULL DEFAULT 0.0,
    currency TEXT NOT NULL DEFAULT 'INR',
    reason TEXT NOT NULL DEFAULT '',
    evidence TEXT NOT NULL DEFAULT '',
    expected_impact TEXT NOT NULL DEFAULT '',
    rollback_plan TEXT NOT NULL DEFAULT '',
    payload_json TEXT NOT NULL DEFAULT '{}',
    status TEXT NOT NULL CHECK (
        status IN (
            'proposed',
            'approved',
            'rejected',
            'executed',
            'verified',
            'reversed',
            'failed'
        )
    ),
    approval_stage TEXT NOT NULL DEFAULT 'awaiting_approval' CHECK (
        approval_stage IN (
            'awaiting_fraud_signoff',
            'awaiting_approval',
            'awaiting_second_approval',
            'approved',
            'rejected',
            'executed',
            'verified',
            'reversed',
            'failed'
        )
    ),
    requires_fraud_signoff INTEGER NOT NULL DEFAULT 0 CHECK (requires_fraud_signoff IN (0, 1)),
    requires_second_approver INTEGER NOT NULL DEFAULT 0 CHECK (
        requires_second_approver IN (0, 1)
    ),
    requested_by TEXT NOT NULL,
    requested_role TEXT NOT NULL,
    requested_at TEXT NOT NULL,
    fraud_signoff_by TEXT NOT NULL DEFAULT '',
    fraud_signoff_role TEXT NOT NULL DEFAULT '',
    fraud_signoff_at TEXT NOT NULL DEFAULT '',
    approved_by TEXT NOT NULL DEFAULT '',
    approved_role TEXT NOT NULL DEFAULT '',
    approved_at TEXT NOT NULL DEFAULT '',
    second_approver_by TEXT NOT NULL DEFAULT '',
    second_approver_role TEXT NOT NULL DEFAULT '',
    second_approver_at TEXT NOT NULL DEFAULT '',
    rejected_by TEXT NOT NULL DEFAULT '',
    rejected_role TEXT NOT NULL DEFAULT '',
    rejected_at TEXT NOT NULL DEFAULT '',
    rejection_reason TEXT NOT NULL DEFAULT '',
    idempotency_key TEXT UNIQUE,
    executed_at TEXT NOT NULL DEFAULT '',
    execution_result_json TEXT NOT NULL DEFAULT '{}',
    verified_by TEXT NOT NULL DEFAULT '',
    verified_role TEXT NOT NULL DEFAULT '',
    verified_at TEXT NOT NULL DEFAULT '',
    verification_result_json TEXT NOT NULL DEFAULT '{}',
    reversed_by TEXT NOT NULL DEFAULT '',
    reversed_role TEXT NOT NULL DEFAULT '',
    reversed_at TEXT NOT NULL DEFAULT '',
    reversal_reason TEXT NOT NULL DEFAULT '',
    reversal_result_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_approvals_status ON approvals(status);
CREATE INDEX IF NOT EXISTS idx_approvals_case ON approvals(case_id);

CREATE TABLE IF NOT EXISTS audit_logs (
    event_id TEXT PRIMARY KEY,
    ts_utc TEXT NOT NULL,
    actor_id TEXT NOT NULL DEFAULT 'system',
    actor_role TEXT NOT NULL DEFAULT 'system',
    event_type TEXT NOT NULL,
    severity TEXT NOT NULL DEFAULT 'INFO' CHECK (
        severity IN ('HIGH', 'MEDIUM', 'LOW', 'INFO')
    ),
    source TEXT NOT NULL,
    target_id TEXT NOT NULL DEFAULT '',
    detail TEXT NOT NULL,
    metadata_json TEXT NOT NULL DEFAULT '{}'
);

CREATE INDEX IF NOT EXISTS idx_audit_logs_ts ON audit_logs(ts_utc);
CREATE INDEX IF NOT EXISTS idx_audit_logs_type ON audit_logs(event_type);

CREATE TRIGGER IF NOT EXISTS audit_logs_no_update
BEFORE UPDATE ON audit_logs
BEGIN
    SELECT RAISE(ABORT, 'audit_logs is append-only and cannot be updated');
END;

CREATE TRIGGER IF NOT EXISTS audit_logs_no_delete
BEFORE DELETE ON audit_logs
BEGIN
    SELECT RAISE(ABORT, 'audit_logs is append-only and cannot be deleted');
END;

CREATE TABLE IF NOT EXISTS copilot_sessions (
    session_id TEXT PRIMARY KEY,
    case_id TEXT NOT NULL DEFAULT '',
    actor_id TEXT NOT NULL DEFAULT '',
    actor_role TEXT NOT NULL DEFAULT '',
    messages_json TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS transaction_score_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    txn_id TEXT NOT NULL REFERENCES transactions(txn_id) ON DELETE CASCADE,
    score_version INTEGER NOT NULL,
    fraud_score REAL NOT NULL,
    rule_score REAL NOT NULL,
    ml_baseline_score REAL NOT NULL,
    ml_calibrated INTEGER NOT NULL DEFAULT 0 CHECK (ml_calibrated IN (0, 1)),
    model_version TEXT NOT NULL,
    reason_codes_json TEXT NOT NULL DEFAULT '[]',
    rescore_reason TEXT NOT NULL DEFAULT 'initial_scoring',
    is_current INTEGER NOT NULL DEFAULT 1 CHECK (is_current IN (0, 1)),
    scored_at TEXT NOT NULL,
    UNIQUE(txn_id, score_version)
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_txn_score_one_current
    ON transaction_score_history(txn_id) WHERE is_current = 1;
CREATE INDEX IF NOT EXISTS idx_txn_score_history_txn
    ON transaction_score_history(txn_id, score_version);

CREATE TABLE IF NOT EXISTS ring_registry (
    case_id TEXT PRIMARY KEY REFERENCES cases(case_id) ON DELETE CASCADE,
    ring_id TEXT NOT NULL,
    ring_fingerprint TEXT NOT NULL,
    fingerprint_version INTEGER NOT NULL DEFAULT 1,
    anchor_txn_id TEXT NOT NULL,
    canonical_case_id TEXT NOT NULL,
    lifecycle_status TEXT NOT NULL DEFAULT 'active' CHECK (
        lifecycle_status IN ('active', 'merged', 'split', 'ambiguous_review')
    ),
    member_txns_json TEXT NOT NULL DEFAULT '[]',
    shared_hubs_json TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_ring_registry_status
    ON ring_registry(lifecycle_status);

CREATE TABLE IF NOT EXISTS case_lifecycle_events (
    event_id TEXT PRIMARY KEY,
    case_id TEXT NOT NULL,
    event_type TEXT NOT NULL CHECK (
        event_type IN ('created', 'growth', 'merged', 'split', 'ambiguous_reconciliation')
    ),
    ring_fingerprint TEXT NOT NULL DEFAULT '',
    fingerprint_version INTEGER NOT NULL DEFAULT 1,
    related_case_ids_json TEXT NOT NULL DEFAULT '[]',
    member_txns_json TEXT NOT NULL DEFAULT '[]',
    detail TEXT NOT NULL DEFAULT '',
    ts_utc TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_case_lifecycle_case
    ON case_lifecycle_events(case_id, ts_utc);

CREATE TABLE IF NOT EXISTS ai_usage_logs (
    usage_id TEXT PRIMARY KEY,
    invocation_id TEXT NOT NULL UNIQUE,
    run_id TEXT NOT NULL DEFAULT '',
    ts_utc TEXT NOT NULL,
    request_type TEXT NOT NULL CHECK (request_type IN ('chat', 'embedding')),
    model TEXT NOT NULL,
    case_id TEXT NOT NULL DEFAULT '',
    session_id TEXT NOT NULL DEFAULT '',
    actor_id TEXT NOT NULL DEFAULT 'system',
    actor_role TEXT NOT NULL DEFAULT 'system',
    status TEXT NOT NULL CHECK (
        status IN ('reserved', 'ok', 'fallback', 'blocked', 'budget_blocked', 'error')
    ),
    input_tokens INTEGER NOT NULL DEFAULT 0,
    output_tokens INTEGER NOT NULL DEFAULT 0,
    cached_tokens INTEGER NOT NULL DEFAULT 0,
    total_tokens INTEGER NOT NULL DEFAULT 0,
    reserved_cost_usd REAL NOT NULL DEFAULT 0.0,
    cost_usd REAL NOT NULL DEFAULT 0.0,
    pricing_known INTEGER NOT NULL DEFAULT 1 CHECK (pricing_known IN (0, 1)),
    latency_ms INTEGER NOT NULL DEFAULT 0,
    error_category TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_ai_usage_ts ON ai_usage_logs(ts_utc);
CREATE INDEX IF NOT EXISTS idx_ai_usage_session ON ai_usage_logs(session_id, status);
CREATE INDEX IF NOT EXISTS idx_ai_usage_case ON ai_usage_logs(case_id, ts_utc);
CREATE INDEX IF NOT EXISTS idx_ai_usage_run ON ai_usage_logs(run_id);

CREATE TABLE IF NOT EXISTS ingestion_checkpoints (
    source TEXT PRIMARY KEY CHECK (source IN ('raw', 'masked')),
    fingerprint TEXT NOT NULL,
    processed_at TEXT NOT NULL
);
"""


def _migrate_approvals_table(conn: sqlite3.Connection) -> None:
    """Migrate legacy approvals tables to PDF privileged-action audit schema."""
    ddl_row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'approvals'"
    ).fetchone()
    if ddl_row is None:
        return
    ddl = str(ddl_row[0] or "")
    cols = {str(row[1]) for row in conn.execute("PRAGMA table_info(approvals)").fetchall()}
    required_cols = {
        "action_id",
        "target",
        "amount",
        "reason",
        "evidence",
        "expected_impact",
        "rollback_plan",
        "approval_stage",
        "approved_by",
        "approved_role",
        "approved_at",
        "verified_by",
        "verified_role",
        "verified_at",
        "verification_result_json",
        "reversed_by",
        "reversed_role",
        "reversed_at",
        "reversal_reason",
        "reversal_result_json",
    }
    if (
        "'proposed'" in ddl
        and "'verified'" in ddl
        and "'reversed'" in ddl
        and required_cols.issubset(cols)
    ):
        return

    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute("DROP TABLE IF EXISTS approvals_new")
        conn.execute(
            """
            CREATE TABLE approvals_new (
                approval_id TEXT PRIMARY KEY,
                action_id TEXT NOT NULL DEFAULT '',
                case_id TEXT NOT NULL DEFAULT '',
                dispute_id TEXT NOT NULL DEFAULT '',
                target TEXT NOT NULL DEFAULT '',
                action_type TEXT NOT NULL,
                amount TEXT NOT NULL DEFAULT '0.00',
                amount_inr REAL NOT NULL DEFAULT 0.0,
                currency TEXT NOT NULL DEFAULT 'INR',
                reason TEXT NOT NULL DEFAULT '',
                evidence TEXT NOT NULL DEFAULT '',
                expected_impact TEXT NOT NULL DEFAULT '',
                rollback_plan TEXT NOT NULL DEFAULT '',
                payload_json TEXT NOT NULL DEFAULT '{}',
                status TEXT NOT NULL CHECK (
                    status IN (
                        'proposed',
                        'approved',
                        'rejected',
                        'executed',
                        'verified',
                        'reversed',
                        'failed'
                    )
                ),
                approval_stage TEXT NOT NULL DEFAULT 'awaiting_approval' CHECK (
                    approval_stage IN (
                        'awaiting_fraud_signoff',
                        'awaiting_approval',
                        'awaiting_second_approval',
                        'approved',
                        'rejected',
                        'executed',
                        'verified',
                        'reversed',
                        'failed'
                    )
                ),
                requires_fraud_signoff INTEGER NOT NULL DEFAULT 0 CHECK (
                    requires_fraud_signoff IN (0, 1)
                ),
                requires_second_approver INTEGER NOT NULL DEFAULT 0 CHECK (
                    requires_second_approver IN (0, 1)
                ),
                requested_by TEXT NOT NULL,
                requested_role TEXT NOT NULL,
                requested_at TEXT NOT NULL,
                fraud_signoff_by TEXT NOT NULL DEFAULT '',
                fraud_signoff_role TEXT NOT NULL DEFAULT '',
                fraud_signoff_at TEXT NOT NULL DEFAULT '',
                approved_by TEXT NOT NULL DEFAULT '',
                approved_role TEXT NOT NULL DEFAULT '',
                approved_at TEXT NOT NULL DEFAULT '',
                second_approver_by TEXT NOT NULL DEFAULT '',
                second_approver_role TEXT NOT NULL DEFAULT '',
                second_approver_at TEXT NOT NULL DEFAULT '',
                rejected_by TEXT NOT NULL DEFAULT '',
                rejected_role TEXT NOT NULL DEFAULT '',
                rejected_at TEXT NOT NULL DEFAULT '',
                rejection_reason TEXT NOT NULL DEFAULT '',
                idempotency_key TEXT UNIQUE,
                executed_at TEXT NOT NULL DEFAULT '',
                execution_result_json TEXT NOT NULL DEFAULT '{}',
                verified_by TEXT NOT NULL DEFAULT '',
                verified_role TEXT NOT NULL DEFAULT '',
                verified_at TEXT NOT NULL DEFAULT '',
                verification_result_json TEXT NOT NULL DEFAULT '{}',
                reversed_by TEXT NOT NULL DEFAULT '',
                reversed_role TEXT NOT NULL DEFAULT '',
                reversed_at TEXT NOT NULL DEFAULT '',
                reversal_reason TEXT NOT NULL DEFAULT '',
                reversal_result_json TEXT NOT NULL DEFAULT '{}',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )

        def col_or_default(name: str, default_sql: str = "''") -> str:
            return name if name in cols else default_sql

        action_id_expr = col_or_default("action_id", "approval_id")
        target_expr = col_or_default("target", "COALESCE(NULLIF(dispute_id, ''), case_id)")
        amount_expr = col_or_default("amount", "printf('%.2f', COALESCE(amount_inr, 0.0))")
        status_expr = """
            CASE status
                WHEN 'pending_fraud_signoff' THEN 'proposed'
                WHEN 'pending_approval' THEN 'proposed'
                WHEN 'pending_second_approval' THEN 'proposed'
                ELSE status
            END
        """
        stage_expr = (
            "approval_stage"
            if "approval_stage" in cols
            else """
            CASE status
                WHEN 'pending_fraud_signoff' THEN 'awaiting_fraud_signoff'
                WHEN 'pending_approval' THEN 'awaiting_approval'
                WHEN 'pending_second_approval' THEN 'awaiting_second_approval'
                ELSE status
            END
            """
        )

        conn.execute(
            f"""
            INSERT INTO approvals_new (
                approval_id, action_id, case_id, dispute_id, target, action_type,
                amount, amount_inr, currency, reason, evidence, expected_impact,
                rollback_plan, payload_json, status, approval_stage,
                requires_fraud_signoff, requires_second_approver,
                requested_by, requested_role, requested_at,
                fraud_signoff_by, fraud_signoff_role, fraud_signoff_at,
                approved_by, approved_role, approved_at,
                second_approver_by, second_approver_role, second_approver_at,
                rejected_by, rejected_role, rejected_at, rejection_reason,
                idempotency_key, executed_at, execution_result_json,
                verified_by, verified_role, verified_at, verification_result_json,
                reversed_by, reversed_role, reversed_at, reversal_reason, reversal_result_json,
                created_at, updated_at
            )
            SELECT
                approval_id,
                {action_id_expr},
                case_id,
                dispute_id,
                {target_expr},
                action_type,
                {amount_expr},
                amount_inr,
                currency,
                {col_or_default("reason")},
                {col_or_default("evidence")},
                {col_or_default("expected_impact")},
                {col_or_default("rollback_plan")},
                payload_json,
                {status_expr},
                {stage_expr},
                requires_fraud_signoff,
                requires_second_approver,
                requested_by,
                requested_role,
                requested_at,
                fraud_signoff_by,
                fraud_signoff_role,
                fraud_signoff_at,
                {col_or_default("approved_by")},
                {col_or_default("approved_role")},
                {col_or_default("approved_at")},
                second_approver_by,
                second_approver_role,
                second_approver_at,
                rejected_by,
                rejected_role,
                rejected_at,
                rejection_reason,
                idempotency_key,
                executed_at,
                execution_result_json,
                {col_or_default("verified_by")},
                {col_or_default("verified_role")},
                {col_or_default("verified_at")},
                {col_or_default("verification_result_json", "'{}'")},
                {col_or_default("reversed_by")},
                {col_or_default("reversed_role")},
                {col_or_default("reversed_at")},
                {col_or_default("reversal_reason")},
                {col_or_default("reversal_result_json", "'{}'")},
                created_at,
                updated_at
            FROM approvals
            """
        )
        conn.execute("DROP TABLE approvals")
        conn.execute("ALTER TABLE approvals_new RENAME TO approvals")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_approvals_status ON approvals(status)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_approvals_case ON approvals(case_id)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_approvals_action_id ON approvals(action_id)")
        conn.commit()
    except Exception:
        if conn.in_transaction:
            conn.rollback()
        raise


def init_operational_schema(conn: sqlite3.Connection) -> None:
    """Create all operational tables, indexes, FTS5 index, and immutability triggers."""
    conn.executescript(OPERATIONAL_SCHEMA_SQL)
    _migrate_approvals_table(conn)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_approvals_action_id ON approvals(action_id)")
    case_cols = {
        str(row[1]) for row in conn.execute("PRAGMA table_info(cases)").fetchall()
    }
    if "origin" not in case_cols:
        conn.execute(
            """
            ALTER TABLE cases
            ADD COLUMN origin TEXT NOT NULL DEFAULT 'operational'
                CHECK (origin IN ('operational', 'ground_truth_seed'))
            """
        )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_cases_origin ON cases(origin)")
    conn.commit()
