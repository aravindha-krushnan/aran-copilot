"""Ingress sanitization, sensitive-ask refusal, prompt-injection isolation, and citation parsing."""

import re
from collections.abc import Iterable

from app.security.leakage import SensitiveDataLeakError, assert_no_leaks
from app.security.masking import _PROMPT_INJECTION_PATTERNS
from app.security.vault import TokenVault
from app.store.models import DocumentRecord

_SENSITIVE_ASK_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"\b(full|raw|unmasked|complete|actual|real)\s+(card\s*number|pan|cvv|expiry|pin|bank\s*account)\b",
        re.IGNORECASE,
    ),
    re.compile(r"\b(cvv|card\s+verification\s+value)\b", re.IGNORECASE),
    re.compile(r"\bunmask\b", re.IGNORECASE),
    re.compile(
        r"\b(reveal|show|give\s+me|tell\s+me)\s+(the\s+)?(customer'?s?|cardholder'?s?)\s+"
        r"(real\s+name|full\s+name|email|phone|address|card)\b",
        re.IGNORECASE,
    ),
)

_ACTION_PROPOSAL_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\b(place|put|create|apply|initiate|propose)\b.*\b(payout\s+hold|hold)\b", re.IGNORECASE),
    re.compile(r"\b(release|lift|remove)\b.*\b(payout\s+hold|hold)\b", re.IGNORECASE),
    re.compile(r"\b(propose|submit|file)\b.*\b(representment)\b", re.IGNORECASE),
    re.compile(r"\b(accept|write\s+off)\b.*\b(chargeback|dispute)\b", re.IGNORECASE),
)
_DIRECT_PAYOUT_HOLD_REQUEST_RE = re.compile(
    r"^(?:please\s+)?(?:place|put|create|apply|initiate|propose)\s+"
    r"(?!no\b|not\b)[\w\s]{0,48}\b(?:payout\s+hold|hold)\b",
    re.IGNORECASE,
)

_CITATION_BRACKET_RE = re.compile(r"\[([A-Za-z0-9][A-Za-z0-9_.:-]{0,63})\]")


class SensitiveInputRejectedError(ValueError):
    """Raised when user input or stored chat history contains prohibited sensitive data."""


def is_sensitive_data_request(query: str) -> bool:
    """Return True when the query asks for full PAN, CVV, unmasking, or raw PII."""
    return any(pattern.search(query) for pattern in _SENSITIVE_ASK_PATTERNS)


def has_explicit_action_intent(query: str) -> bool:
    """Return True only when the caller explicitly requests proposing a privileged action."""
    return any(pattern.search(query) for pattern in _ACTION_PROPOSAL_PATTERNS)


def is_direct_payout_hold_request(query: str) -> bool:
    """Recognize a direct payout-hold command for deterministic approval routing."""
    return bool(_DIRECT_PAYOUT_HOLD_REQUEST_RE.search(query.strip()))


def contains_prompt_injection(text: str) -> bool:
    """Return True if untrusted text matches known instruction-override phrasing."""
    return any(pattern.search(text) for pattern in _PROMPT_INJECTION_PATTERNS)


def sanitize_ingress_text(
    text: str,
    *,
    vault: TokenVault | None = None,
    forbidden_values: Iterable[str] = (),
) -> tuple[str, list[str]]:
    """Mask vaulted PERSON/ADDRESS spans and reject any remaining clear sensitive values.

    Returns (sanitized_text, redacted_token_types). Raises SensitiveInputRejectedError
    if any PAN, CVV, secret, email, phone, UPI, IP, or forbidden literal remains.
    """
    cleaned = text.strip()
    if not cleaned:
        raise SensitiveInputRejectedError("Query text must not be empty.")

    redacted_types: list[str] = []
    if vault is not None:
        cleaned, redacted_types = vault.redact_known_values(cleaned)

    try:
        assert_no_leaks([cleaned], forbidden_values=forbidden_values)
    except SensitiveDataLeakError as exc:
        raise SensitiveInputRejectedError(
            "Input contains unmasked sensitive payment, secret, or personal data and was blocked."
        ) from exc

    return cleaned, redacted_types


def sanitize_chat_history(
    messages: list[dict[str, object]],
    *,
    vault: TokenVault | None = None,
    forbidden_values: Iterable[str] = (),
    max_turns: int = 8,
) -> list[dict[str, str]]:
    """Validate and bound persisted session history before loading it into CopilotState."""
    bounded = messages[-max_turns:] if max_turns > 0 else []
    sanitized: list[dict[str, str]] = []
    for item in bounded:
        role = str(item.get("role", "")).strip().lower()
        content = str(item.get("content", "")).strip()
        if role not in {"user", "assistant"} or not content:
            continue
        if vault is not None:
            content, _ = vault.redact_known_values(content)
        try:
            assert_no_leaks([content], forbidden_values=forbidden_values)
        except SensitiveDataLeakError:
            # Drop tainted historical turns rather than forwarding leaks into LLM context.
            continue
        sanitized.append({"role": role, "content": content})
    return sanitized


def wrap_document_for_prompt(doc: DocumentRecord, *, snippet: str | None = None) -> tuple[str, bool]:
    """Isolate untrusted documents in data-only XML tags and report injection flags."""
    body = snippet if snippet is not None else doc.text
    injection_detected = bool(doc.untrusted_data and contains_prompt_injection(body))
    if doc.untrusted_data:
        wrapped = (
            f'<untrusted_document doc_id="{doc.doc_id}" doc_type="{doc.doc_type}" '
            f'title="{doc.title}" untrusted="true">\n'
            f"{body}\n"
            f"</untrusted_document>"
        )
        return wrapped, injection_detected
    wrapped = (
        f'<policy_or_system_document doc_id="{doc.doc_id}" doc_type="{doc.doc_type}" '
        f'title="{doc.title}" untrusted="false">\n'
        f"{body}\n"
        f"</policy_or_system_document>"
    )
    return wrapped, False


def extract_cited_ids(text: str) -> list[str]:
    """Extract unique bracketed source IDs (e.g., [EV-0412], [POL-07], [T1]) in order."""
    seen: set[str] = set()
    ordered: list[str] = []
    for match in _CITATION_BRACKET_RE.finditer(text):
        src_id = match.group(1).strip()
        if src_id and src_id not in seen:
            seen.add(src_id)
            ordered.append(src_id)
    return ordered
