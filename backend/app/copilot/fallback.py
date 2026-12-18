"""Deterministic degraded-mode fallback when LLM provider or AI budget is unavailable."""

from app.copilot.models import (
    CaseDisputeSyncEvent,
    Citation,
    CopilotResponse,
    DisputeFindings,
    FraudAssessment,
    MerchantRiskFindings,
    RingFindings,
)
from app.copilot.tools import CopilotToolSuite
from app.security.leakage import assert_no_leaks


def run_degraded_fallback(
    *,
    tools: CopilotToolSuite,
    session_id: str,
    run_id: str,
    case_id: str,
    dispute_id: str,
    merchant_id: str,
    user_query: str,
    reason_code: str,
    forbidden_values: tuple[str, ...] = (),
) -> CopilotResponse:
    """Answer using deterministic scoring, ring graph, deadlines, and BM25 search without LLM."""
    lowered = user_query.lower()
    sections: list[str] = [
        (
            f"Degraded mode active ({reason_code}): LLM synthesis is unavailable; "
            "showing deterministic operational data."
        )
    ]
    missing_evidence: list[str] = []

    fraud_assessment: FraudAssessment | None = None
    ring_findings: RingFindings | None = None
    dispute_sync: CaseDisputeSyncEvent | None = None
    dispute_findings: DisputeFindings | None = None
    merchant_findings: MerchantRiskFindings | None = None

    eff_case_id = case_id.strip()
    eff_dispute_id = dispute_id.strip()
    eff_merchant_id = merchant_id.strip()

    if not eff_case_id and any(
        term in lowered for term in ("ring", "shared device", "shared subnet")
    ):
        message = "A case ID is required to verify the ring graph and similar cases."
        missing_evidence.append(message)
        sections.append(message)

    if eff_case_id:
        overview = tools.execute_tool("fraud_triage", "get_case_overview", {"case_id": eff_case_id})
        scores = tools.execute_tool("fraud_triage", "get_transaction_scores", {"case_id": eff_case_id})
        if overview.get("found"):
            auth_confirmed = bool(scores.get("authoritative_confirmed", False))
            max_score = scores.get("max_fraud_score")
            reasons = sorted((scores.get("reason_code_counts") or {}).keys())  # type: ignore[union-attr]
            txn_ids = [
                str(t["txn_id"])
                for t in (scores.get("transactions") or [])  # type: ignore[union-attr]
                if isinstance(t, dict)
            ]
            advisory = (
                "suspected_fraud"
                if (isinstance(max_score, (int, float)) and max_score >= 70.0)
                else "low_risk"
            )
            fraud_assessment = FraudAssessment(
                assessment=advisory,
                authoritative_confirmed=auth_confirmed,
                max_fraud_score=float(max_score) if isinstance(max_score, (int, float)) else None,
                reason_codes=reasons,
                key_txn_ids=txn_ids,
                summary=(
                    f"[{eff_case_id}] Deterministic max_fraud_score={max_score}, "
                    f"reason_codes={', '.join(reasons) or 'none'}."
                ),
                cited_source_ids=[eff_case_id, *txn_ids],
            )
            sections.append(fraud_assessment.summary)

            ring_data = tools.execute_tool(
                "ring_investigation", "get_device_and_ring_graph", {"case_id": eff_case_id}
            )
            if ring_data.get("found"):
                hubs = list(ring_data.get("shared_hubs") or [])  # type: ignore[arg-type]
                ring_id = str(ring_data.get("ring_id", ""))
                ring_findings = RingFindings(
                    ring_detected=bool(ring_id or hubs),
                    ring_id=ring_id,
                    shared_hubs=[str(h) for h in hubs],
                    linked_merchants=[str(m) for m in (ring_data.get("linked_merchants") or [])],  # type: ignore[union-attr]
                    linked_customers=[str(c) for c in (ring_data.get("linked_customers") or [])],  # type: ignore[union-attr]
                    summary=(
                        f"Ring {ring_id or eff_case_id}: shared hubs {', '.join(hubs) or 'none'}, "
                        f"merchants {', '.join(ring_data.get('linked_merchants') or [])}."  # type: ignore[arg-type]
                    ),
                    cited_source_ids=[c for c in (eff_case_id, ring_id) if c],
                )
                sections.append(ring_findings.summary)

    if eff_dispute_id or any(
        kw in lowered for kw in ("dispute", "chargeback", "deadline", "representment", "pol-07")
    ):
        deadlines = tools.execute_tool("dispute", "list_dispute_deadlines", {"status": "open"})
        dispute_list = deadlines.get("disputes") or []
        if eff_dispute_id or eff_case_id:
            detail = tools.execute_tool("dispute", "get_dispute_detail", {"dispute_id": eff_dispute_id})
            if detail.get("found"):
                did = str(detail["dispute_id"])
                ring_linked = bool(detail.get("operational_ring_linked", False))
                req_second = bool(detail.get("requires_second_approver", False))
                search_res = tools.execute_tool(
                    "dispute",
                    "search_evidence_and_policies",
                    {"query": f"{user_query} POL-07", "case_id": eff_case_id or None, "limit": 5},
                )
                hit_ids = [
                    str(h["doc_id"])
                    for h in (search_res.get("hits") or [])  # type: ignore[union-attr]
                    if isinstance(h, dict)
                ]
                if ring_linked:
                    dispute_sync = CaseDisputeSyncEvent(
                        triggered=True,
                        trigger_basis="suspected_fraud_with_ring_signals",
                        affected_dispute_ids=[did],
                        pol07_fraud_signoff_required=True,
                        detail=f"Linked dispute [{did}] requires POL-07 fraud_lead sign-off.",
                    )
                dispute_findings = DisputeFindings(
                    dispute_ids=[did],
                    due_at=str(detail.get("due_at", "")),
                    pol07_ready=False,
                    requires_fraud_signoff=ring_linked,
                    requires_second_approver=req_second,
                    missing_evidence=[
                        "Human recipient-signed delivery proof verification and LLM narrative synthesis unavailable in degraded mode."
                    ],
                    summary=(
                        f"Dispute [{did}] ({detail.get('reason_code')}, {detail.get('amount_inr')} "
                        f"{detail.get('currency')}, due_at={detail.get('due_at')}); "
                        f"ring_signoff_required={ring_linked}, second_approver={req_second}."
                    ),
                    cited_source_ids=[did, *hit_ids],
                )
                missing_evidence.extend(dispute_findings.missing_evidence)
                sections.append(dispute_findings.summary)
        elif isinstance(dispute_list, list) and dispute_list:
            top_items = [
                f"[{d['dispute_id']}] due {d['due_at']} (within_48h={d['within_48h']})"
                for d in dispute_list[:5]
                if isinstance(d, dict)
            ]
            sections.append("Open dispute deadlines: " + "; ".join(top_items))

    if eff_merchant_id or "merchant" in lowered or "refund" in lowered or "payout" in lowered:
        m_res = tools.execute_tool(
            "merchant_risk", "get_merchant_risk_metrics", {"merchant_id": eff_merchant_id}
        )
        if m_res.get("found"):
            mid = str(m_res["merchant_id"])
            merchant_findings = MerchantRiskFindings(
                merchant_id=mid,
                risk_tier=str(m_res.get("risk_tier", "")),
                chargeback_rate_pct=float(m_res.get("chargeback_rate_pct", 0.0)),  # type: ignore[arg-type]
                payout_hold_active=bool(m_res.get("payout_hold_active", False)),
                diagnosis="insufficient_evidence",
                summary=(
                    f"Merchant [{mid}]: risk_tier={m_res.get('risk_tier')}, "
                    f"chargeback_rate_pct={m_res.get('chargeback_rate_pct')}%, "
                    f"payout_hold_active={m_res.get('payout_hold_active')}."
                ),
                cited_source_ids=[mid],
            )
            sections.append(merchant_findings.summary)

    if len(sections) == 1:
        search_res = tools.execute_tool(
            "dispute",
            "search_evidence_and_policies",
            {"query": user_query, "case_id": eff_case_id or None, "limit": 5},
        )
        hits = search_res.get("hits") or []
        if isinstance(hits, list) and hits:
            doc_labels = [f"[{h['doc_id']}] ({h['title']})" for h in hits if isinstance(h, dict)]
            sections.append("Matched documents: " + ", ".join(doc_labels))
        else:
            missing_evidence.append("No matching operational records or documents found.")

    answer = "\n".join(sections)
    assert_no_leaks([answer], forbidden_values=forbidden_values)

    citations = [
        Citation(**meta)  # type: ignore[arg-type]
        for meta in tools.retrieved_sources.values()
    ]
    warnings = list(tools.warnings)
    warnings.append(f"LLM unavailable ({reason_code}); returned deterministic degraded-mode output.")

    return CopilotResponse(
        session_id=session_id,
        run_id=run_id,
        case_id=eff_case_id,
        answer=answer,
        abstained=bool(missing_evidence),
        refused=False,
        degraded_mode=True,
        citations=citations,
        missing_evidence=missing_evidence,
        proposed_actions=list(tools.proposed_actions),
        fraud_assessment=fraud_assessment,
        ring_findings=ring_findings,
        dispute_sync_event=dispute_sync,
        dispute_findings=dispute_findings,
        merchant_risk_findings=merchant_findings,
        agents_executed=["degraded_fallback"],
        warnings=warnings,
    )
