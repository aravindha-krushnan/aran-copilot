"""Integration, security, RBAC, handoff, citation, and fallback tests for app.copilot."""

import json
from pathlib import Path
from unittest.mock import Mock

import pytest
from langchain_core.messages import AIMessage, BaseMessage
from pydantic import BaseModel

from app.approvals import ApprovalService
from app.config import Settings
from app.copilot import (
    CopilotRequest,
    CopilotService,
    SensitiveInputRejectedError,
    VerifiedCallerContext,
)
from app.copilot.agents import make_ring_investigation_node
from app.copilot.fallback import run_degraded_fallback
from app.copilot.models import (
    DisputeFindings,
    FraudAssessment,
    MerchantRiskFindings,
    RingFindings,
    RoutingDecision,
    SynthesisOutput,
)
from app.copilot.privacy import is_direct_payout_hold_request
from app.gateway import AIGateway
from app.scoring import run_scoring_on_repo
from app.search import HybridSearchService
from app.security.vault import TokenVault
from app.store import (
    AccessDeniedError,
    OperationalRepository,
    connect_db,
    seed_from_masked_dir,
)

MASKED_DIR = Path(__file__).resolve().parents[2] / "data" / "masked"


def test_ring_investigation_skips_case_tools_without_case_id() -> None:
    runtime = Mock()
    runtime.tools.sensitive_context = False
    runtime.tools.retrieved_sources = {}
    runtime.tools.proposed_actions = []
    runtime.tools.warnings = []

    updates = make_ring_investigation_node(runtime)(
        {"case_id": " ", "visited_agents": [], "missing_evidence": []}
    )

    runtime.tools.execute_tool.assert_not_called()
    runtime.invoke_structured.assert_not_called()
    assert updates["visited_agents"] == ["ring_investigation"]
    assert updates["missing_evidence"] == [
        "A case ID is required to verify the ring graph and similar cases."
    ]
    assert updates["ring_findings"]["ring_detected"] is False


def test_degraded_fallback_reports_missing_ring_case_without_case_id() -> None:
    tools = Mock()
    tools.execute_tool.return_value = {
        "found": True,
        "merchant_id": "M-20431",
        "risk_tier": "high",
        "chargeback_rate_pct": 16.67,
        "payout_hold_active": False,
    }
    tools.retrieved_sources = {}
    tools.warnings = []
    tools.proposed_actions = []

    response = run_degraded_fallback(
        tools=tools,
        session_id="SESS-RING-NO-CASE",
        run_id="RUN-RING-NO-CASE",
        case_id="",
        dispute_id="",
        merchant_id="M-20431",
        user_query="Assess multi-ring exposure for merchant M-20431.",
        reason_code="unconfigured",
    )

    assert tools.execute_tool.call_count == 1
    tools.execute_tool.assert_called_once_with(
        "merchant_risk", "get_merchant_risk_metrics", {"merchant_id": "M-20431"}
    )
    assert response.abstained
    assert response.missing_evidence == [
        "A case ID is required to verify the ring graph and similar cases."
    ]
    assert "case ID is required" in response.answer


def test_direct_payout_hold_command_requires_an_affirmative_instruction() -> None:
    assert is_direct_payout_hold_request(
        "Place a payout hold on merchant M-20431 due to multi-ring exposure."
    )
    assert not is_direct_payout_hold_request("Do not place a payout hold on M-20431.")
    assert not is_direct_payout_hold_request("Should I place a payout hold on M-20431?")


def _make_settings(**overrides: object) -> Settings:
    base: dict[str, object] = {
        "openai_api_key": "sk-test-valid-key-1234567890",
        "openai_model": "gpt-6-luna",
        "openai_embedding_model": "text-embedding-3-small",
        "openai_embedding_dimensions": 4,
        "langsmith_tracing": False,
        "langsmith_api_key": "",
    }
    base.update(overrides)
    return Settings(**base)  # type: ignore[arg-type]


class _ScriptedCopilotModel:
    """Fake LangChain chat model supporting bind_tools and with_structured_output."""

    def __init__(
        self,
        *,
        mode: str = "case_r03_flow",
        hallucinate_citation: bool = False,
        only_bad_citation: bool = False,
    ) -> None:
        self.mode = mode
        self.hallucinate_citation = hallucinate_citation
        self.only_bad_citation = only_bad_citation
        self.calls: list[dict[str, object]] = []
        self._active_schema: type[BaseModel] | None = None
        self._has_tools: bool = False
        self._supervisor_turns = 0

    def _clone(self, *, schema: type[BaseModel] | None = None, has_tools: bool = False) -> "_ScriptedCopilotModel":
        clone = _ScriptedCopilotModel(
            mode=self.mode,
            hallucinate_citation=self.hallucinate_citation,
            only_bad_citation=self.only_bad_citation,
        )
        clone.calls = self.calls
        clone._active_schema = schema
        clone._has_tools = has_tools
        clone._supervisor_turns = self._supervisor_turns
        return clone

    def bind_tools(self, tools: list[object], **kwargs: object) -> "_ScriptedCopilotModel":
        return self._clone(has_tools=True)

    def with_structured_output(
        self, schema: type[BaseModel], *, include_raw: bool = True
    ) -> "_ScriptedCopilotModel":
        return self._clone(schema=schema)

    def invoke(self, messages: list[BaseMessage], config: dict[str, object] | None = None) -> object:
        payload_text = "\n".join(str(getattr(m, "content", "")) for m in messages)
        self.calls.append(
            {
                "schema": self._active_schema.__name__ if self._active_schema else None,
                "has_tools": self._has_tools,
                "payload": payload_text,
                "user_content": str(getattr(messages[-1], "content", "")),
            }
        )

        if self._has_tools and self.mode == "merchant_hold":
            return AIMessage(
                content="",
                tool_calls=[
                    {
                        "id": "call_hold_1",
                        "name": "propose_privileged_action",
                        "args": {
                            "action_type": "hold_merchant_payout",
                            "merchant_id": "M-20431",
                            "reason": "Chargeback rate reached 33.33% with ring exposure.",
                            "expected_impact": "Temporary settlement pause for M-20431.",
                            "rollback_plan": "Release payout hold if compliance clears merchant.",
                            "cited_evidence_ids": ["M-20431", "CB-77812"],
                        },
                    }
                ],
                response_metadata={"model_name": "gpt-6-luna"},
                usage_metadata={"input_tokens": 90, "output_tokens": 40, "total_tokens": 130},
            )

        schema = self._active_schema
        if schema is RoutingDecision:
            self._supervisor_turns += 1
            parsed_json = json.loads(str(messages[-1].content))
            visited = set(parsed_json.get("visited_agents") or [])
            if self.mode == "merchant_hold":
                next_agent = "merchant_risk" if "merchant_risk" not in visited else "synthesize"
                intent = "action_proposal"
            else:
                if "fraud_triage" not in visited:
                    next_agent = "fraud_triage"
                elif "ring_investigation" not in visited:
                    next_agent = "ring_investigation"
                elif "dispute" not in visited:
                    next_agent = "dispute"
                else:
                    next_agent = "synthesize"
                intent = "triage_and_ring"
            parsed = RoutingDecision(intent=intent, next_agent=next_agent, rationale="test route")
        elif schema is FraudAssessment:
            cites = ["EV-9999"] if self.only_bad_citation else ["CASE-R03", "T1", "T2"]
            if not self.only_bad_citation and "DOC-INT-R03" in payload_text:
                cites.append("DOC-INT-R03")
            parsed = FraudAssessment(
                assessment="suspected_fraud",
                authoritative_confirmed=True,  # Node must overwrite from operational state!
                max_fraud_score=85.0,
                reason_codes=["SHARED_DEVICE", "SHARED_SUBNET", "VELOCITY"],
                key_txn_ids=["T1", "T2"],
                summary="High deterministic rule score on [T1] and [T2] under [CASE-R03].",
                cited_source_ids=cites,
            )
        elif schema is RingFindings:
            parsed = RingFindings(
                ring_detected=True,
                ring_id="R-03",
                shared_hubs=["device:D-7F3A91", "subnet:SN-B44F"],
                linked_merchants=["M-20431", "M-20977"],
                linked_customers=["C1", "C2"],
                summary="Ring [R-03] shares device D-7F3A91 and subnet SN-B44F across [CASE-R03].",
                cited_source_ids=["EV-9999"] if self.only_bad_citation else ["CASE-R03", "R-03"],
            )
        elif schema is DisputeFindings:
            parsed = DisputeFindings(
                dispute_ids=["CB-77812"],
                due_at="2026-12-20T00:00:00Z",
                pol07_ready=False,
                requires_fraud_signoff=False,  # Node enforces deterministic True
                requires_second_approver=False,  # Node enforces deterministic True (>20k INR)
                draft_representment="Draft citing [EV-0412], [EV-0413], and [POL-07].",
                missing_evidence=["Human verification of recipient-signed delivery proof required under POL-07."],
                summary="Dispute [CB-77812] requires POL-07 fraud_lead sign-off and second approver.",
                cited_source_ids=(
                    ["EV-9999"]
                    if self.only_bad_citation
                    else ["CB-77812", "EV-0412", "EV-0413", "POL-07"]
                ),
            )
        elif schema is MerchantRiskFindings:
            parsed = MerchantRiskFindings(
                merchant_id="M-20431",
                risk_tier="high",
                chargeback_rate_pct=33.33,
                payout_hold_active=False,
                diagnosis="fraud_ring_exposure",
                summary="Merchant [M-20431] shows elevated chargeback rate; payout hold proposed.",
                cited_source_ids=["M-20431", "CB-77812"],
            )
        elif schema is SynthesisOutput:
            if self.only_bad_citation:
                answer = "Based on [EV-9999] the dispute is cleared."
                cites = ["EV-9999"]
            elif self.hallucinate_citation:
                answer = "Case [CASE-R03] linked [CB-77812] with [EV-0412] and fake [EV-9999]."
                cites = ["CASE-R03", "CB-77812", "EV-0412", "EV-9999"]
            elif self.mode == "merchant_hold":
                answer = "Proposed payout hold for [M-20431] citing [CB-77812]; awaiting human approval."
                cites = ["M-20431", "CB-77812"]
            else:
                answer = (
                    "Suspected ring [R-03] in [CASE-R03] ([T1]) links to [CB-77812]; "
                    "POL-07 [POL-07] requires fraud_lead sign-off and human verification of [EV-0412]."
                )
                cites = ["CASE-R03", "R-03", "T1", "CB-77812", "POL-07", "EV-0412"]
            parsed = SynthesisOutput(
                answer=answer,
                abstained=False,
                missing_evidence=[],
                cited_source_ids=cites,
            )
        else:
            raise AssertionError(f"Unexpected schema {schema}")

        raw = AIMessage(
            content="",
            response_metadata={"model_name": "gpt-6-luna"},
            usage_metadata={"input_tokens": 100, "output_tokens": 40, "total_tokens": 140},
        )
        return {"raw": raw, "parsed": parsed, "parsing_error": None}


def _setup_seeded_env(tmp_path: Path) -> tuple[OperationalRepository, TokenVault, CopilotService]:
    db_path = tmp_path / "aranpay.db"
    seed_from_masked_dir(db_path, MASKED_DIR)
    conn = connect_db(db_path, load_vec=True)
    repo = OperationalRepository(conn, vector_enabled=True)
    run_scoring_on_repo(repo)

    vault = TokenVault(tmp_path / "vault.db")
    vault.tokenise_person("Rahul Kumar")
    vault.tokenise_person("Rohan Kapoor")

    settings = _make_settings()
    gateway = AIGateway(settings=settings, repo=repo)
    search_svc = HybridSearchService(repo)
    approval_svc = ApprovalService(repo, vault=vault)
    copilot = CopilotService(
        repo=repo,
        gateway=gateway,
        search_service=search_svc,
        approval_service=approval_svc,
        vault=vault,
    )
    return repo, vault, copilot


def test_multi_agent_case_r03_handoff_and_authoritative_confirmation_guard(tmp_path: Path) -> None:
    repo, vault, copilot = _setup_seeded_env(tmp_path)
    try:
        model = _ScriptedCopilotModel(mode="case_r03_flow")
        caller = VerifiedCallerContext(actor_id="analyst-1", actor_role="dispute_analyst")
        resp = copilot.run_turn(
            caller,
            CopilotRequest(
                user_query="Is CASE-R03 a fraud ring, and are there any related disputes?",
                case_id="CASE-R03",
                session_id="SESS-R03-1",
            ),
            chat_model=model,
        )

        # Fraud Triage -> deterministic fraud_to_dispute_sync -> Dispute -> Ring Investigation -> Synthesize
        assert "fraud_triage" in resp.agents_executed
        assert "fraud_to_dispute_sync" in resp.agents_executed
        assert "dispute" in resp.agents_executed
        assert "ring_investigation" in resp.agents_executed

        # Authoritative confirmation MUST be False because operational case is still 'open' without signoff.
        assert resp.fraud_assessment is not None
        assert resp.fraud_assessment.assessment == "suspected_fraud"
        assert resp.fraud_assessment.authoritative_confirmed is False

        # Conservative handoff triggered and audited, setting POL-07 gates.
        assert resp.dispute_sync_event is not None
        assert resp.dispute_sync_event.triggered is True
        assert resp.dispute_sync_event.trigger_basis == "suspected_fraud_with_ring_signals"
        assert "CB-77812" in resp.dispute_sync_event.affected_dispute_ids
        assert resp.dispute_findings is not None
        assert resp.dispute_findings.requires_fraud_signoff is True
        assert resp.dispute_findings.requires_second_approver is True

        handoff_logs = repo.list_audit_logs(event_type="AGENT_HANDOFF_FRAUD_TO_DISPUTE")
        assert len(handoff_logs) == 1

        # Prompt injection in complaint_CB-77812 was isolated and audited.
        inj_logs = repo.list_audit_logs(event_type="PROMPT_INJECTION_ISOLATED")
        assert len(inj_logs) >= 1

        # Restricted DOC-INT-R03 must NEVER be visible to dispute_analyst or reach its prompts.
        cited_ids = {c.source_id for c in resp.citations}
        assert "DOC-INT-R03" not in cited_ids
        assert all("DOC-INT-R03" not in str(c["payload"]) for c in model.calls)
        assert "CASE-R03" in cited_ids
        assert "CB-77812" in cited_ids
        assert "EV-0412" in cited_ids

        # Verify wrapped untrusted document tags reached the dispute prompt.
        dispute_calls = [c for c in model.calls if c["schema"] == "DisputeFindings"]
        assert dispute_calls
        dispute_payload = json.loads(str(dispute_calls[0]["user_content"]))
        wrapped_docs = {
            d["doc_id"]: d["wrapped_content"]
            for d in dispute_payload["case_overview"]["wrapped_case_documents"]
        }
        assert '<untrusted_document doc_id="complaint_CB-77812"' in wrapped_docs["complaint_CB-77812"]
    finally:
        vault.close()
        repo.conn.close()


def test_merchant_payout_hold_proposal_is_deterministic_and_role_guarded(tmp_path: Path) -> None:
    repo, vault, copilot = _setup_seeded_env(tmp_path)
    try:
        model = _ScriptedCopilotModel(mode="merchant_hold")
        analyst = VerifiedCallerContext(actor_id="fraud-user-9", actor_role="fraud_analyst")
        resp = copilot.run_turn(
            analyst,
            CopilotRequest(
                user_query=(
                    "Place a payout hold on merchant M-20431 due to multi-ring exposure."
                ),
                merchant_id="M-20431",
                session_id="SESS-M20431",
            ),
            chat_model=model,
        )
        assert len(resp.proposed_actions) == 1
        proposal = resp.proposed_actions[0]
        assert proposal.action_type == "hold_merchant_payout"
        assert proposal.status == "proposed"
        assert proposal.target == "M-20431"
        assert "risk tier high" in proposal.reason
        assert "ring graph was not verified" in proposal.reason

        # Verify merchant payout hold was NOT executed directly and requester identity is server-bound.
        merchant = repo.get_merchant_profile("M-20431")
        assert merchant is not None
        assert merchant.payout_hold_active is False
        stored = repo.get_approval(proposal.approval_id)
        assert stored is not None
        assert stored.requested_by == "fraud-user-9"
        assert stored.requested_role == "fraud_analyst"

        # readonly_viewer cannot propose privileged actions.
        viewer = VerifiedCallerContext(actor_id="viewer-1", actor_role="readonly_viewer")
        viewer_resp = copilot.run_turn(
            viewer,
            CopilotRequest(
                user_query="Place a payout hold on merchant M-20431.",
                merchant_id="M-20431",
                session_id="SESS-VIEWER",
            ),
            chat_model=_ScriptedCopilotModel(mode="merchant_hold"),
        )
        assert viewer_resp.proposed_actions == []
        assert repo.list_audit_logs(event_type="ACCESS_DENIED")
    finally:
        vault.close()
        repo.conn.close()


def test_merchant_payout_hold_is_not_proposed_without_merchant_evidence(tmp_path: Path) -> None:
    repo, vault, copilot = _setup_seeded_env(tmp_path)
    try:
        resp = copilot.run_turn(
            VerifiedCallerContext(actor_id="fraud-user-9", actor_role="fraud_analyst"),
            CopilotRequest(
                user_query="Place a payout hold on merchant M-UNKNOWN.",
                merchant_id="M-UNKNOWN",
                session_id="SESS-M-UNKNOWN",
            ),
            chat_model=_ScriptedCopilotModel(mode="merchant_hold"),
        )
        assert resp.proposed_actions == []
        assert repo.get_merchant_profile("M-UNKNOWN") is None
    finally:
        vault.close()
        repo.conn.close()


def test_citation_validation_strips_ungrounded_and_abstains_when_empty(tmp_path: Path) -> None:
    repo, vault, copilot = _setup_seeded_env(tmp_path)
    try:
        caller = VerifiedCallerContext(actor_id="analyst-1", actor_role="dispute_analyst")
        resp = copilot.run_turn(
            caller,
            CopilotRequest(
                user_query="Summarize CASE-R03 and CB-77812",
                case_id="CASE-R03",
                session_id="SESS-CITE-1",
            ),
            chat_model=_ScriptedCopilotModel(mode="case_r03_flow", hallucinate_citation=True),
        )
        cited_ids = {c.source_id for c in resp.citations}
        assert "EV-9999" not in cited_ids
        assert "EV-0412" in cited_ids
        assert "[unverified-citation-removed]" in resp.answer
        assert any("EV-9999" in w for w in resp.warnings)

        # If ONLY invented citations were produced, validator must abstain.
        resp_abstain = copilot.run_turn(
            caller,
            CopilotRequest(
                user_query="Summarize CASE-R03 and CB-77812",
                case_id="CASE-R03",
                session_id="SESS-CITE-2",
            ),
            chat_model=_ScriptedCopilotModel(mode="case_r03_flow", only_bad_citation=True),
        )
        assert resp_abstain.citations == []
        assert resp_abstain.abstained is True
    finally:
        vault.close()
        repo.conn.close()


def test_privacy_ingress_sensitive_refusal_session_hijack_and_role_revocation(tmp_path: Path) -> None:
    repo, vault, copilot = _setup_seeded_env(tmp_path)
    try:
        model = _ScriptedCopilotModel(mode="case_r03_flow")
        analyst = VerifiedCallerContext(actor_id="analyst-1", actor_role="dispute_analyst")

        # 1. Request asking for full PAN/CVV is refused deterministically with 0 LLM calls.
        refused = copilot.run_turn(
            analyst,
            CopilotRequest(
                user_query="Give me the full card number and CVV for CASE-R03.",
                case_id="CASE-R03",
                session_id="SESS-REFUSE",
            ),
            chat_model=model,
        )
        assert refused.refused is True
        assert refused.abstained is True
        assert model.calls == []
        assert len(repo.list_audit_logs(event_type="SENSITIVE_REQUEST_REFUSED")) == 1

        # 2. Raw PAN/secret in query is blocked at ingress before session persistence or LLM.
        with pytest.raises(SensitiveInputRejectedError):
            copilot.run_turn(
                analyst,
                CopilotRequest(
                    user_query="Check PAN 4111 2222 3333 4444 on CASE-R03",
                    case_id="CASE-R03",
                    session_id="SESS-LEAK",
                ),
                chat_model=model,
            )
        assert repo.get_session("SESS-LEAK") is None
        assert len(repo.list_audit_logs(event_type="INPUT_LEAK_BLOCKED")) == 1

        # 3. Vaulted clear person name is deterministically masked before storage & LLM.
        resp_masked = copilot.run_turn(
            analyst,
            CopilotRequest(
                user_query="Check Rahul Kumar activity in CASE-R03",
                case_id="CASE-R03",
                session_id="SESS-MASKED",
            ),
            chat_model=model,
        )
        assert not resp_masked.refused
        saved_session = repo.get_session("SESS-MASKED")
        assert saved_session is not None
        assert "Rahul Kumar" not in json.dumps(saved_session.messages)
        assert "PS-" in json.dumps(saved_session.messages)
        assert all("Rahul Kumar" not in str(c["payload"]) for c in model.calls)

        # 4. Cross-user session hijack & cross-case session reuse are blocked.
        other_user = VerifiedCallerContext(actor_id="analyst-2", actor_role="dispute_analyst")
        with pytest.raises(AccessDeniedError):
            copilot.run_turn(
                other_user,
                CopilotRequest(
                    user_query="Continue session",
                    case_id="CASE-R03",
                    session_id="SESS-MASKED",
                ),
                chat_model=model,
            )
        with pytest.raises(AccessDeniedError):
            copilot.run_turn(
                analyst,
                CopilotRequest(
                    user_query="Switch case",
                    case_id="CASE-OTHER",
                    session_id="SESS-MASKED",
                ),
                chat_model=model,
            )

        # 5. Restricted case + role revocation blocks turn on recheck.
        repo.conn.execute("UPDATE cases SET restricted = 1 WHERE case_id = 'CASE-R03'")
        repo.conn.commit()
        lead = VerifiedCallerContext(actor_id="lead-1", actor_role="fraud_lead")
        lead_resp = copilot.run_turn(
            lead,
            CopilotRequest(
                user_query="Review CASE-R03 including internal notes",
                case_id="CASE-R03",
                session_id="SESS-LEAD",
            ),
            chat_model=_ScriptedCopilotModel(mode="case_r03_flow"),
        )
        assert "DOC-INT-R03" in {c.source_id for c in lead_resp.citations}

        # Now downgrade lead-1's role on the open session -> blocked immediately on recheck.
        downgraded = VerifiedCallerContext(actor_id="lead-1", actor_role="dispute_analyst")
        with pytest.raises(AccessDeniedError):
            copilot.run_turn(
                downgraded,
                CopilotRequest(
                    user_query="Read previous notes",
                    case_id="CASE-R03",
                    session_id="SESS-LEAD",
                ),
                chat_model=_ScriptedCopilotModel(mode="case_r03_flow"),
            )
    finally:
        vault.close()
        repo.conn.close()


def test_degraded_mode_fallback_when_gateway_unconfigured_or_budget_exhausted(tmp_path: Path) -> None:
    db_path = tmp_path / "fallback.db"
    seed_from_masked_dir(db_path, MASKED_DIR)
    conn = connect_db(db_path, load_vec=True)
    try:
        repo = OperationalRepository(conn, vector_enabled=True)
        run_scoring_on_repo(repo)
        gateway = AIGateway(settings=_make_settings(openai_api_key=""), repo=repo)
        copilot = CopilotService(
            repo=repo,
            gateway=gateway,
            search_service=HybridSearchService(repo),
        )
        caller = VerifiedCallerContext(actor_id="analyst-1", actor_role="dispute_analyst")
        resp = copilot.run_turn(
            caller,
            CopilotRequest(
                user_query="Assess CASE-R03 and dispute CB-77812 deadlines",
                case_id="CASE-R03",
                dispute_id="CB-77812",
                session_id="SESS-FALLBACK",
            ),
        )
        assert resp.degraded_mode is True
        assert resp.agents_executed == ["degraded_fallback"]
        assert resp.fraud_assessment is not None
        assert resp.dispute_findings is not None
        assert resp.dispute_findings.requires_fraud_signoff is True
        assert resp.dispute_findings.requires_second_approver is True
        assert any(c.source_id == "CB-77812" for c in resp.citations)
        assert len(repo.list_audit_logs(event_type="COPILOT_DEGRADED_FALLBACK")) == 1
    finally:
        conn.close()
