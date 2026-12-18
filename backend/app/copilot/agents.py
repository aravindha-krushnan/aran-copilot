"""LangGraph node implementations for supervisor, specialist agents, handoff, and validation."""

import json
import re
from collections.abc import Callable

from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import BaseModel

from app.copilot.models import (
    CaseDisputeSyncEvent,
    CopilotState,
    DisputeFindings,
    FraudAssessment,
    MerchantRiskFindings,
    RingFindings,
    RoutingDecision,
    SynthesisOutput,
    VerifiedCallerContext,
)
from app.copilot.privacy import (
    extract_cited_ids,
    has_explicit_action_intent,
    is_direct_payout_hold_request,
    is_sensitive_data_request,
)
from app.copilot.prompts import (
    DISPUTE_AGENT_PROMPT,
    FRAUD_TRIAGE_PROMPT,
    MERCHANT_RISK_PROMPT,
    RING_INVESTIGATION_PROMPT,
    SUPERVISOR_SYSTEM_PROMPT,
    SYNTHESIS_PROMPT,
)
from app.copilot.tools import CopilotToolSuite
from app.gateway.client import AIGateway
from app.gateway.models import GatewayCallContext
from app.security.leakage import assert_no_leaks
from app.store.repository import KNOWN_ROLES, AccessDeniedError, OperationalRepository

_RING_REASON_CODES = frozenset({"SHARED_DEVICE", "SHARED_SUBNET"})
_CITATION_TOKEN_RE = re.compile(r"\[([A-Za-z0-9][A-Za-z0-9_.:-]{0,63})\]")


class CopilotRuntime:
    """Holds per-turn dependencies injected into LangGraph nodes outside LLM state."""

    def __init__(
        self,
        *,
        gateway: AIGateway,
        repo: OperationalRepository,
        tools: CopilotToolSuite,
        caller: VerifiedCallerContext,
        chat_model: object | None = None,
        forbidden_values: tuple[str, ...] = (),
    ) -> None:
        self.gateway = gateway
        self.repo = repo
        self.tools = tools
        self.caller = caller
        self.chat_model = chat_model
        self.forbidden_values = forbidden_values

    def call_context(self, state: CopilotState, node_name: str) -> GatewayCallContext:
        return GatewayCallContext(
            run_id=str(state.get("run_id", "")),
            case_id=str(state.get("case_id", "")),
            session_id=str(state.get("session_id", "")),
            actor_id=self.caller.actor_id,
            actor_role=self.caller.actor_role,
            sensitive=bool(state.get("sensitive_context", False) or self.tools.sensitive_context),
        )

    def invoke_structured[TModel: BaseModel](
        self,
        state: CopilotState,
        *,
        node_name: str,
        system_prompt: str,
        user_payload: dict[str, object],
        schema: type[TModel],
    ) -> TModel:
        messages = [
            SystemMessage(content=system_prompt),
            HumanMessage(content=json.dumps(user_payload, sort_keys=True, default=str)),
        ]
        _res, parsed = self.gateway.invoke_structured(
            messages,
            schema,
            context=self.call_context(state, node_name),
            forbidden_values=self.forbidden_values,
            chat_model=self.chat_model,
        )
        return parsed

    def run_optional_tool_turn(
        self,
        state: CopilotState,
        *,
        agent_name: str,
        system_prompt: str,
        user_payload: dict[str, object],
    ) -> list[dict[str, object]]:
        lc_tools = self.tools.get_langchain_tools(agent_name)
        if not lc_tools:
            return []
        messages = [
            SystemMessage(content=system_prompt),
            HumanMessage(content=json.dumps(user_payload, sort_keys=True, default=str)),
        ]
        res = self.gateway.invoke_chat(
            messages,
            context=self.call_context(state, f"{agent_name}_tools"),
            forbidden_values=self.forbidden_values,
            chat_model=self.chat_model,
            tools=lc_tools,
        )
        outcomes: list[dict[str, object]] = []
        for tc in res.tool_calls:
            outcomes.append(
                {
                    "tool": tc.name,
                    "result": self.tools.execute_tool(agent_name, tc.name, tc.args),
                }
            )
        return outcomes


def _sync_tool_metadata_to_state(runtime: CopilotRuntime, state: CopilotState) -> dict[str, object]:
    return {
        "sensitive_context": bool(
            state.get("sensitive_context", False) or runtime.tools.sensitive_context
        ),
        "retrieved_sources": dict(runtime.tools.retrieved_sources),
        "proposed_actions": [p.model_dump(mode="json") for p in runtime.tools.proposed_actions],
        "warnings": list(runtime.tools.warnings),
    }


def make_rbac_and_input_guard_node(runtime: CopilotRuntime) -> Callable[[CopilotState], CopilotState]:
    def rbac_and_input_guard(state: CopilotState) -> CopilotState:
        role = runtime.caller.actor_role.strip().lower()
        if role not in KNOWN_ROLES:
            runtime.repo.append_audit_log(
                actor_id=runtime.caller.actor_id,
                actor_role=role or "unknown",
                event_type="ACCESS_DENIED",
                severity="MEDIUM",
                source="copilot.guard",
                target_id=str(state.get("case_id", "")),
                detail=f"Unknown role '{role}' denied copilot access.",
            )
            raise AccessDeniedError(f"Role '{role}' is not authorized to use the copilot.")

        query = str(state.get("user_query", ""))
        if is_sensitive_data_request(query):
            return {
                "intent": "refused_sensitive",
                "refused": True,
                "abstained": True,
            }

        case_id = str(state.get("case_id", "")).strip()
        if case_id:
            detail = runtime.tools._load_case(case_id)
            if detail is not None and detail.case.restricted:
                return {
                    "refused": False,
                    "sensitive_context": True,
                }

        return {"refused": False}

    return rbac_and_input_guard


def make_refuse_and_audit_node(runtime: CopilotRuntime) -> Callable[[CopilotState], CopilotState]:
    def refuse_and_audit(state: CopilotState) -> CopilotState:
        case_id = str(state.get("case_id", ""))
        runtime.repo.append_audit_log(
            actor_id=runtime.caller.actor_id,
            actor_role=runtime.caller.actor_role,
            event_type="SENSITIVE_REQUEST_REFUSED",
            severity="MEDIUM",
            source="copilot.guard",
            target_id=case_id or runtime.caller.actor_id,
            detail=(
                "Refused copilot request asking for raw PAN, CVV, unmasking, or clear PII. "
                "Unmasking is restricted to entitled roles via the audited UI unmask endpoint."
            ),
        )
        msg = (
            "Request refused: I cannot retrieve, display, or unmask full card numbers (PAN), "
            "CVVs, or clear personal data. Payment data is masked under PCI DSS controls; "
            "entitled roles (fraud_lead, compliance_officer) may use the audited UI unmask "
            "workflow if authorized."
        )
        return {
            "refused": True,
            "abstained": True,
            "citations": [],
            "final_response": msg,
        }

    return refuse_and_audit


def make_supervisor_node(runtime: CopilotRuntime) -> Callable[[CopilotState], CopilotState]:
    def supervisor_node(state: CopilotState) -> CopilotState:
        step_count = int(state.get("step_count", 0))
        max_steps = int(state.get("max_steps", 8))
        visited = list(state.get("visited_agents", []))

        if step_count >= max_steps:
            return {"next_agent": "synthesize", "step_count": step_count + 1}

        payload = {
            "user_query": state.get("user_query", ""),
            "case_id": state.get("case_id", ""),
            "dispute_id": state.get("dispute_id", ""),
            "merchant_id": state.get("merchant_id", ""),
            "chat_history": state.get("chat_history", []),
            "visited_agents": visited,
            "completed": {
                "fraud_assessment": bool(state.get("fraud_assessment")),
                "ring_findings": bool(state.get("ring_findings")),
                "dispute_sync_event": bool(state.get("dispute_sync_event")),
                "dispute_findings": bool(state.get("dispute_findings")),
                "merchant_risk_findings": bool(state.get("merchant_risk_findings")),
            },
        }
        decision = runtime.invoke_structured(
            state,
            node_name="supervisor",
            system_prompt=SUPERVISOR_SYSTEM_PROMPT,
            user_payload=payload,
            schema=RoutingDecision,
        )

        chosen = decision.next_agent
        if chosen != "synthesize" and chosen in visited:
            chosen = "synthesize"

        return {
            "intent": state.get("intent") or decision.intent,
            "next_agent": chosen,
            "step_count": step_count + 1,
        }

    return supervisor_node


def make_fraud_triage_node(runtime: CopilotRuntime) -> Callable[[CopilotState], CopilotState]:
    def fraud_triage_node(state: CopilotState) -> CopilotState:
        case_id = str(state.get("case_id", ""))
        overview = runtime.tools.execute_tool("fraud_triage", "get_case_overview", {"case_id": case_id})
        scores = runtime.tools.execute_tool(
            "fraud_triage", "get_transaction_scores", {"case_id": case_id}
        )
        evidence = runtime.tools.execute_tool(
            "fraud_triage",
            "search_evidence_and_policies",
            {
                "query": str(state.get("user_query", "")) or case_id,
                "case_id": case_id or None,
                "limit": 4,
            },
        )

        parsed = runtime.invoke_structured(
            state,
            node_name="fraud_triage",
            system_prompt=FRAUD_TRIAGE_PROMPT,
            user_payload={
                "user_query": state.get("user_query", ""),
                "case_overview": overview,
                "transaction_scores": scores,
                "related_documents": evidence,
            },
            schema=FraudAssessment,
        )

        # Enforce authoritative confirmation strictly from operational state (never LLM output).
        auth_confirmed = bool(scores.get("authoritative_confirmed", False))
        parsed = parsed.model_copy(
            update={
                "authoritative_confirmed": auth_confirmed,
                "max_fraud_score": (
                    scores.get("max_fraud_score")
                    if scores.get("max_fraud_score") is not None
                    else parsed.max_fraud_score
                ),
            }
        )

        visited = list(state.get("visited_agents", []))
        if "fraud_triage" not in visited:
            visited.append("fraud_triage")

        updates: CopilotState = {
            "fraud_assessment": parsed.model_dump(mode="json"),
            "visited_agents": visited,
            **_sync_tool_metadata_to_state(runtime, state),  # type: ignore[typeddict-item]
        }
        return updates

    return fraud_triage_node


def should_sync_fraud_to_dispute(state: CopilotState) -> str:
    """Route deterministically to fraud_to_dispute_sync when fraud + disputes intersect."""
    if state.get("dispute_sync_event"):
        return "supervisor"

    fa = state.get("fraud_assessment") or {}
    if not isinstance(fa, dict):
        return "supervisor"

    auth_confirmed = bool(fa.get("authoritative_confirmed", False))
    assessment = str(fa.get("assessment", ""))
    codes = {str(c) for c in (fa.get("reason_codes") or []) if isinstance(c, str)}

    case_id = str(state.get("case_id", "")).strip()
    dispute_id = str(state.get("dispute_id", "")).strip()
    has_dispute_context = bool(dispute_id)
    if not has_dispute_context and state.get("retrieved_sources"):
        has_dispute_context = any(
            meta.get("source_type") == "chargeback"
            for meta in state["retrieved_sources"].values()
            if isinstance(meta, dict)
        )

    if not has_dispute_context and not case_id:
        return "supervisor"

    ring_signal = bool(codes & _RING_REASON_CODES) or any(
        isinstance(meta, dict) and meta.get("source_type") == "ring"
        for meta in (state.get("retrieved_sources") or {}).values()
    )
    if auth_confirmed or (assessment == "suspected_fraud" and ring_signal):
        return "fraud_to_dispute_sync"
    return "supervisor"


def make_fraud_to_dispute_sync_node(runtime: CopilotRuntime) -> Callable[[CopilotState], CopilotState]:
    def fraud_to_dispute_sync_node(state: CopilotState) -> CopilotState:
        fa = state.get("fraud_assessment") or {}
        auth_confirmed = bool(fa.get("authoritative_confirmed", False))
        case_id = str(state.get("case_id", "")).strip()

        dispute_ids: list[str] = []
        if state.get("dispute_id"):
            dispute_ids.append(str(state["dispute_id"]))
        if case_id:
            detail = runtime.tools._load_case(case_id)
            if detail is not None:
                for cb in detail.chargebacks:
                    if cb.dispute_id not in dispute_ids:
                        dispute_ids.append(cb.dispute_id)

        if not dispute_ids:
            event = CaseDisputeSyncEvent(
                triggered=False,
                trigger_basis="none",
                detail="No linked disputes found for fraud-to-dispute handoff.",
            )
            return {"dispute_sync_event": event.model_dump(mode="json")}

        basis = (
            "authoritative_confirmed_fraud"
            if auth_confirmed
            else "suspected_fraud_with_ring_signals"
        )
        detail_msg = (
            f"Fraud-to-dispute handoff ({basis}) linked disputes {', '.join(dispute_ids)}; "
            "conservative POL-07 fraud_lead sign-off gate active."
        )
        audit = runtime.repo.append_audit_log(
            actor_id=runtime.caller.actor_id,
            actor_role=runtime.caller.actor_role,
            event_type="AGENT_HANDOFF_FRAUD_TO_DISPUTE",
            severity="INFO",
            source="copilot.fraud_to_dispute_sync",
            target_id=",".join(dispute_ids),
            detail=detail_msg,
            metadata={"case_id": case_id, "basis": basis, "dispute_ids": dispute_ids},
        )
        if case_id and auth_confirmed:
            runtime.repo.append_case_operational_note(
                case_id,
                note=detail_msg,
            )

        event = CaseDisputeSyncEvent(
            triggered=True,
            trigger_basis=basis,  # type: ignore[arg-type]
            affected_dispute_ids=dispute_ids,
            pol07_fraud_signoff_required=True,
            audit_event_id=audit.event_id,
            detail=detail_msg,
        )
        visited = list(state.get("visited_agents", []))
        if "fraud_to_dispute_sync" not in visited:
            visited.append("fraud_to_dispute_sync")
        return {
            "dispute_sync_event": event.model_dump(mode="json"),
            "visited_agents": visited,
        }

    return fraud_to_dispute_sync_node


def make_ring_investigation_node(runtime: CopilotRuntime) -> Callable[[CopilotState], CopilotState]:
    def ring_investigation_node(state: CopilotState) -> CopilotState:
        case_id = str(state.get("case_id", "")).strip()
        visited = list(state.get("visited_agents", []))
        if "ring_investigation" not in visited:
            visited.append("ring_investigation")

        if not case_id:
            message = "A case ID is required to verify the ring graph and similar cases."
            missing = list(state.get("missing_evidence", []))
            if message not in missing:
                missing.append(message)
            skipped = RingFindings(summary=message)
            return {
                "ring_findings": skipped.model_dump(mode="json"),
                "visited_agents": visited,
                "missing_evidence": missing,
                **_sync_tool_metadata_to_state(runtime, state),  # type: ignore[typeddict-item]
            }

        overview = runtime.tools.execute_tool(
            "ring_investigation", "get_case_overview", {"case_id": case_id}
        )
        graph_data = runtime.tools.execute_tool(
            "ring_investigation", "get_device_and_ring_graph", {"case_id": case_id}
        )
        similar = runtime.tools.execute_tool(
            "ring_investigation", "find_similar_cases", {"case_id": case_id}
        )

        parsed = runtime.invoke_structured(
            state,
            node_name="ring_investigation",
            system_prompt=RING_INVESTIGATION_PROMPT,
            user_payload={
                "user_query": state.get("user_query", ""),
                "case_overview": overview,
                "ring_graph": graph_data,
                "similar_cases": similar,
            },
            schema=RingFindings,
        )
        return {
            "ring_findings": parsed.model_dump(mode="json"),
            "visited_agents": visited,
            **_sync_tool_metadata_to_state(runtime, state),  # type: ignore[typeddict-item]
        }

    return ring_investigation_node


def make_dispute_node(runtime: CopilotRuntime) -> Callable[[CopilotState], CopilotState]:
    def dispute_node(state: CopilotState) -> CopilotState:
        case_id = str(state.get("case_id", ""))
        dispute_id = str(state.get("dispute_id", ""))
        query = str(state.get("user_query", ""))

        overview = (
            runtime.tools.execute_tool("dispute", "get_case_overview", {"case_id": case_id})
            if case_id
            else {}
        )
        dispute_detail = runtime.tools.execute_tool(
            "dispute", "get_dispute_detail", {"dispute_id": dispute_id}
        )
        deadlines = runtime.tools.execute_tool("dispute", "list_dispute_deadlines", {"status": "open"})
        evidence = runtime.tools.execute_tool(
            "dispute",
            "search_evidence_and_policies",
            {
                "query": f"{query} POL-07 delivery proof representment",
                "case_id": case_id or None,
                "limit": 6,
            },
        )
        policy_hits = runtime.tools.execute_tool(
            "dispute",
            "search_evidence_and_policies",
            {
                "query": "POL-07 Chargeback representment due date fraud ring second approver",
                "doc_type": "policy",
                "limit": 3,
            },
        )

        tool_outcomes: list[dict[str, object]] = []
        if has_explicit_action_intent(query):
            tool_outcomes = runtime.run_optional_tool_turn(
                state,
                agent_name="dispute",
                system_prompt=DISPUTE_AGENT_PROMPT,
                user_payload={
                    "user_query": query,
                    "dispute_detail": dispute_detail,
                    "policy_hits": policy_hits,
                    "dispute_sync_event": state.get("dispute_sync_event", {}),
                },
            )

        parsed = runtime.invoke_structured(
            state,
            node_name="dispute",
            system_prompt=DISPUTE_AGENT_PROMPT,
            user_payload={
                "user_query": query,
                "case_overview": overview,
                "dispute_detail": dispute_detail,
                "open_deadlines": deadlines,
                "evidence_hits": evidence,
                "policy_hits": policy_hits,
                "dispute_sync_event": state.get("dispute_sync_event", {}),
                "action_tool_outcomes": tool_outcomes,
            },
            schema=DisputeFindings,
        )

        # Preserve deterministic POL-07 flags regardless of LLM estimate.
        sync_ev = state.get("dispute_sync_event") or {}
        det_ring_flag = bool(
            dispute_detail.get("operational_ring_linked", False)
            or (isinstance(sync_ev, dict) and sync_ev.get("pol07_fraud_signoff_required", False))
        )
        det_second_approver = bool(dispute_detail.get("requires_second_approver", False))
        parsed = parsed.model_copy(
            update={
                "requires_fraud_signoff": det_ring_flag or parsed.requires_fraud_signoff,
                "requires_second_approver": det_second_approver or parsed.requires_second_approver,
            }
        )

        visited = list(state.get("visited_agents", []))
        if "dispute" not in visited:
            visited.append("dispute")

        missing = list(state.get("missing_evidence", []))
        for item in parsed.missing_evidence:
            if item and item not in missing:
                missing.append(item)

        return {
            "dispute_findings": parsed.model_dump(mode="json"),
            "visited_agents": visited,
            "missing_evidence": missing,
            **_sync_tool_metadata_to_state(runtime, state),  # type: ignore[typeddict-item]
        }

    return dispute_node


def make_merchant_risk_node(runtime: CopilotRuntime) -> Callable[[CopilotState], CopilotState]:
    def merchant_risk_node(state: CopilotState) -> CopilotState:
        merchant_id = str(state.get("merchant_id", ""))
        query = str(state.get("user_query", ""))
        metrics = runtime.tools.execute_tool(
            "merchant_risk", "get_merchant_risk_metrics", {"merchant_id": merchant_id}
        )
        docs = runtime.tools.execute_tool(
            "merchant_risk",
            "search_evidence_and_policies",
            {
                "query": query or f"merchant {merchant_id} refund chargeback",
                "merchant_id": merchant_id or None,
                "limit": 5,
            },
        )

        tool_outcomes: list[dict[str, object]] = []
        if is_direct_payout_hold_request(query) and has_explicit_action_intent(query):
            risk_tier = str(metrics.get("risk_tier", "")).strip().lower()
            chargeback_count = metrics.get("chargeback_count")
            high_risk_transaction_count = metrics.get("high_risk_transaction_count")
            has_risk_signal = (
                risk_tier in {"high", "critical"}
                or (
                    isinstance(chargeback_count, int)
                    and not isinstance(chargeback_count, bool)
                    and chargeback_count > 0
                )
                or (
                    isinstance(high_risk_transaction_count, int)
                    and not isinstance(high_risk_transaction_count, bool)
                    and high_risk_transaction_count > 0
                )
            )
            if (
                metrics.get("found") is True
                and metrics.get("merchant_id") == merchant_id
                and metrics.get("payout_hold_active") is False
                and has_risk_signal
            ):
                citations = [
                    source_id
                    for source_id, source in runtime.tools.retrieved_sources.items()
                    if source.get("source_type") in {"merchant", "chargeback"}
                ]
                risk_details = [f"risk tier {risk_tier}"] if risk_tier else []
                if (
                    isinstance(chargeback_count, int)
                    and not isinstance(chargeback_count, bool)
                    and isinstance(metrics.get("transaction_count"), int)
                ):
                    chargeback_rate = metrics.get("chargeback_rate_pct")
                    rate_detail = (
                        f" ({chargeback_rate}% rate)"
                        if isinstance(chargeback_rate, int | float)
                        and not isinstance(chargeback_rate, bool)
                        else ""
                    )
                    risk_details.append(
                        f"{chargeback_count} chargebacks across "
                        f"{metrics['transaction_count']} transactions{rate_detail}"
                    )
                reason = "Analyst explicitly requested a payout hold. Merchant metrics show "
                reason += ", ".join(risk_details) or "an objective merchant risk signal"
                if not str(state.get("case_id", "")).strip():
                    reason += (
                        "; case-level ring graph was not verified because no case ID was provided"
                    )

                proposal_result = runtime.tools.execute_tool(
                    "merchant_risk",
                    "propose_privileged_action",
                    {
                        "action_type": "hold_merchant_payout",
                        "merchant_id": merchant_id,
                        "target": merchant_id,
                        "reason": reason,
                        "expected_impact": (
                            "Pause further payouts if approved, pending human review of the "
                            "merchant risk signals."
                        ),
                        "rollback_plan": (
                            "If review does not substantiate the risk, reject the proposal or "
                            "use the approval workflow to release the hold."
                        ),
                        "cited_evidence_ids": citations,
                    },
                )
                tool_outcomes.append(
                    {"tool": "propose_privileged_action", "result": proposal_result}
                )
        elif has_explicit_action_intent(query):
            tool_outcomes = runtime.run_optional_tool_turn(
                state,
                agent_name="merchant_risk",
                system_prompt=MERCHANT_RISK_PROMPT,
                user_payload={
                    "user_query": query,
                    "merchant_metrics": metrics,
                    "related_docs": docs,
                },
            )

        parsed = runtime.invoke_structured(
            state,
            node_name="merchant_risk",
            system_prompt=MERCHANT_RISK_PROMPT,
            user_payload={
                "user_query": query,
                "merchant_metrics": metrics,
                "related_docs": docs,
                "action_tool_outcomes": tool_outcomes,
            },
            schema=MerchantRiskFindings,
        )

        visited = list(state.get("visited_agents", []))
        if "merchant_risk" not in visited:
            visited.append("merchant_risk")

        return {
            "merchant_risk_findings": parsed.model_dump(mode="json"),
            "visited_agents": visited,
            **_sync_tool_metadata_to_state(runtime, state),  # type: ignore[typeddict-item]
        }

    return merchant_risk_node


def make_synthesize_node(runtime: CopilotRuntime) -> Callable[[CopilotState], CopilotState]:
    def synthesize_node(state: CopilotState) -> CopilotState:
        payload = {
            "user_query": state.get("user_query", ""),
            "case_id": state.get("case_id", ""),
            "fraud_assessment": state.get("fraud_assessment"),
            "ring_findings": state.get("ring_findings"),
            "dispute_sync_event": state.get("dispute_sync_event"),
            "dispute_findings": state.get("dispute_findings"),
            "merchant_risk_findings": state.get("merchant_risk_findings"),
            "proposed_actions": state.get("proposed_actions", []),
            "missing_evidence": state.get("missing_evidence", []),
            "available_source_ids": sorted(runtime.tools.retrieved_sources.keys()),
        }
        parsed = runtime.invoke_structured(
            state,
            node_name="synthesize",
            system_prompt=SYNTHESIS_PROMPT,
            user_payload=payload,
            schema=SynthesisOutput,
        )
        missing = list(state.get("missing_evidence", []))
        for item in parsed.missing_evidence:
            if item and item not in missing:
                missing.append(item)
        return {
            "draft_answer": parsed.answer,
            "abstained": parsed.abstained,
            "missing_evidence": missing,
            "draft_cited_ids": parsed.cited_source_ids,
        }

    return synthesize_node


def make_validate_citations_node(runtime: CopilotRuntime) -> Callable[[CopilotState], CopilotState]:
    def validate_citations(state: CopilotState) -> CopilotState:
        retrieved = dict(runtime.tools.retrieved_sources)
        draft_answer = str(state.get("draft_answer", "")).strip()
        warnings = list(state.get("warnings", []))

        candidate_ids: list[str] = []
        for cid in extract_cited_ids(draft_answer):
            if cid not in candidate_ids:
                candidate_ids.append(cid)
        for cid in state.get("draft_cited_ids") or []:
            if isinstance(cid, str) and cid not in candidate_ids:
                candidate_ids.append(cid)
        for key in (
            "fraud_assessment",
            "ring_findings",
            "dispute_findings",
            "merchant_risk_findings",
        ):
            section = state.get(key)
            if isinstance(section, dict):
                for cid in section.get("cited_source_ids") or []:
                    if isinstance(cid, str) and cid not in candidate_ids:
                        candidate_ids.append(cid)

        valid_citations: list[dict[str, str]] = []
        invalid_ids: set[str] = set()
        for cid in candidate_ids:
            meta = retrieved.get(cid)
            if meta is not None:
                valid_citations.append(meta)
            else:
                invalid_ids.add(cid)

        cleaned_answer = draft_answer
        if invalid_ids:
            warnings.append(
                f"Removed ungrounded citation reference(s) not present in retrieved evidence: {', '.join(sorted(invalid_ids))}."
            )
            cleaned_answer = _CITATION_TOKEN_RE.sub(
                lambda m: m.group(0) if m.group(1) in retrieved else "[unverified-citation-removed]",
                cleaned_answer,
            )

        abstained = bool(state.get("abstained", False))
        missing = list(state.get("missing_evidence", []))
        if not valid_citations and invalid_ids:
            abstained = True
            if "No grounded retrieved sources remained after citation validation." not in missing:
                missing.append("No grounded retrieved sources remained after citation validation.")

        assert_no_leaks([cleaned_answer], forbidden_values=runtime.forbidden_values)

        return {
            "citations": valid_citations,
            "warnings": warnings,
            "abstained": abstained,
            "missing_evidence": missing,
            "final_response": cleaned_answer,
        }

    return validate_citations
