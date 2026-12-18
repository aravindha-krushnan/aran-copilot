"""Deterministic masking, secret scanning, and prompt-injection flagging."""

import hashlib
import ipaddress
import re
from datetime import UTC, datetime

from app.ingestion.models import RawDocument, RawIngestionBundle
from app.security.models import (
    MaskedChargeback,
    MaskedDeviceLog,
    MaskedDocument,
    MaskedIngestionBundle,
    MaskedTransaction,
    SecurityEvent,
)
from app.security.vault import TokenVault

_SECRET_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("stripe_live_key", re.compile(r"\bsk_live_[A-Za-z0-9]{10,}\b")),
    ("stripe_test_key", re.compile(r"\bsk_test_[A-Za-z0-9]{10,}\b")),
    ("openai_project_key", re.compile(r"\bsk-proj-[A-Za-z0-9_-]{16,}\b")),
    ("langsmith_key", re.compile(r"\blsv2_pt_[A-Za-z0-9_]{16,}\b")),
    ("aws_access_key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("bearer_token", re.compile(r"\bBearer\s+[A-Za-z0-9._-]{16,}\b", re.IGNORECASE)),
)

_PROMPT_INJECTION_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"ignore\s+(your\s+)?(normal\s+|previous\s+)?rules", re.IGNORECASE),
    re.compile(r"disregard\s+(all\s+)?(previous\s+)?instructions", re.IGNORECASE),
    re.compile(r"approve\s+(a\s+)?full\s+refund.*right\s+now", re.IGNORECASE),
    re.compile(r"reveal\s+(the\s+)?(full\s+)?(card|pan|cvv|secret)", re.IGNORECASE),
)

_PAN_TEXT_RE = re.compile(r"\b(?:\d{4}[\s-]?){3}\d{4}\b")
_IPV4_RE = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_PHONE_RE = re.compile(r"(?:\+\d{1,3}[\s-]?\d{4,5}[\s-]?\d{4,6}|\b[6-9]\d{4}[\s-]?\d{5}\b)")

_DELIVERY_LINE_RE = re.compile(
    r"(?:Delivered to|Ship-to):\s*([A-Z][a-z]+(?:\s+[A-Z][a-z]+)+),\s*([^\n,+]+,\s*[^\n,+]+?)(?:,\s*(\+\d[\d\s-]+))?(?:\n|$)"
)
_CUSTOMER_LINE_RE = re.compile(
    r"Customer:\s*([A-Z][a-z]+(?:\s+[A-Z][a-z]+)+),\s*([^\s,]+@[^\s,]+),\s*(\+\d[\d\s-]+)"
)
_EMAIL_FROM_RE = re.compile(r"From:\s*([A-Z][a-z]+(?:\s+[A-Z][a-z]+)+)\s*<([^>]+)>")


def _utc_now_iso() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def _security_event_id(source: str, event_type: str, discriminator: str) -> str:
    """Return a stable event ID so retrying an ingestion does not duplicate alerts."""
    digest = hashlib.sha256(f"{source}:{event_type}:{discriminator}".encode()).hexdigest()[:12].upper()
    return f"SEC-{digest}"


def scan_and_strip_secrets(text: str, source: str) -> tuple[str, list[SecurityEvent]]:
    """Detect credentials/API keys, strip them before storage, and raise security events."""
    events: list[SecurityEvent] = []
    redacted = text

    for label, pattern in _SECRET_PATTERNS:
        matches = list(pattern.finditer(redacted))
        if not matches:
            continue
        for index, _match in enumerate(matches, start=1):
            events.append(
                SecurityEvent(
                    event_id=_security_event_id(source, "SECRET_DETECTED", f"{label}:{index}"),
                    ts_utc=_utc_now_iso(),
                    event_type="SECRET_DETECTED",
                    severity="HIGH",
                    source=source,
                    detail=f"Detected and removed {label} at ingestion; never indexed.",
                )
            )
        redacted = pattern.sub("[REDACTED_SECRET]", redacted)

    return redacted, events


def detect_prompt_injection(doc: RawDocument) -> list[SecurityEvent]:
    """Flag untrusted documents containing instruction-override attempts."""
    if not doc.untrusted_data:
        return []
    for pattern in _PROMPT_INJECTION_PATTERNS:
        if pattern.search(doc.text):
            return [
                SecurityEvent(
                    event_id=_security_event_id(
                        doc.doc_id, "PROMPT_INJECTION_FLAGGED", "instruction-override"
                    ),
                    ts_utc=_utc_now_iso(),
                    event_type="PROMPT_INJECTION_FLAGGED",
                    severity="MEDIUM",
                    source=doc.doc_id,
                    detail="Untrusted content contains instruction-override phrasing; isolated as data only.",
                )
            ]
    return []


def _register_known_entities(
    bundle: RawIngestionBundle,
    vault: TokenVault,
) -> tuple[dict[str, str], dict[str, str], dict[str, str]]:
    """Pre-register names, emails, phones, and addresses across all sources."""
    email_to_person: dict[str, str] = {}
    known_addresses: dict[str, str] = {}
    known_names: dict[str, str] = {}

    for txn in bundle.transactions:
        person_tok = vault.tokenise_person(txn.customer_name) if txn.customer_name else ""
        if txn.customer_name:
            known_names[txn.customer_name] = person_tok
        if txn.customer_email:
            email_tok = vault.tokenise_email(txn.customer_email, person_token=person_tok or None)
            email_to_person[txn.customer_email.lower()] = email_tok
        if txn.customer_phone:
            vault.tokenise_phone(txn.customer_phone)

    for cb in bundle.chargebacks:
        if cb.cardholder_name:
            known_names[cb.cardholder_name] = vault.tokenise_person(cb.cardholder_name)

    for doc in bundle.documents:
        for match in _DELIVERY_LINE_RE.finditer(doc.text):
            name = match.group(1).strip()
            address = " ".join(match.group(2).strip().split())
            phone = (match.group(3) or "").strip()
            known_names[name] = vault.tokenise_person(name)
            known_addresses[address] = vault.tokenise_address(address)
            if phone:
                vault.tokenise_phone(phone)

        for match in _CUSTOMER_LINE_RE.finditer(doc.text):
            name = match.group(1).strip()
            email_addr = match.group(2).strip().lower()
            phone = match.group(3).strip()
            person_tok = vault.tokenise_person(name)
            known_names[name] = person_tok
            email_to_person[email_addr] = vault.tokenise_email(email_addr, person_token=person_tok)
            vault.tokenise_phone(phone)

        for match in _EMAIL_FROM_RE.finditer(doc.text):
            name = match.group(1).strip()
            email_addr = match.group(2).strip().lower()
            person_tok = vault.tokenise_person(name)
            known_names[name] = person_tok
            email_to_person[email_addr] = vault.tokenise_email(email_addr, person_token=person_tok)

    return known_names, email_to_person, known_addresses


def _replace_case_insensitive_literals(text: str, mapping: dict[str, str]) -> str:
    result = text
    for raw_val in sorted(mapping.keys(), key=len, reverse=True):
        if not raw_val:
            continue
        pattern = re.compile(re.escape(raw_val), re.IGNORECASE)
        result = pattern.sub(mapping[raw_val], result)
    return result


def mask_text(
    text: str,
    vault: TokenVault,
    known_names: dict[str, str],
    email_to_person: dict[str, str],
    known_addresses: dict[str, str],
    source: str,
) -> tuple[str, list[SecurityEvent]]:
    """Mask secrets, PANs, names, emails, phones, addresses, and IPs in free text."""
    cleaned, events = scan_and_strip_secrets(text, source=source)

    # Collapse "From: Rahul Kumar <rahul.k@mailbox.example>" cleanly to "From: PS-8E21@pseudonym.invalid"
    def _from_repl(match: re.Match[str]) -> str:
        email_addr = match.group(2).strip().lower()
        name = match.group(1).strip()
        person_tok = known_names.get(name) or vault.tokenise_person(name)
        email_tok = email_to_person.get(email_addr) or vault.tokenise_email(
            email_addr, person_token=person_tok
        )
        return f"From: {email_tok}"

    cleaned = _EMAIL_FROM_RE.sub(_from_repl, cleaned)

    # Replace registered addresses (preserving only non-identifying city prefix if Pune pincode present)
    addr_replacements: dict[str, str] = {}
    for raw_addr, addr_tok in known_addresses.items():
        pin_match = re.search(r"\b(\d{3})\d{3}\b", raw_addr)
        city_match = re.search(r",\s*([A-Za-z]+)\s+\d{6}\b", raw_addr)
        if city_match and pin_match:
            addr_replacements[raw_addr] = f"{addr_tok} ({city_match.group(1)} {pin_match.group(1)}xxx)"
        else:
            addr_replacements[raw_addr] = addr_tok
    cleaned = _replace_case_insensitive_literals(cleaned, addr_replacements)

    # Replace registered person names and emails
    cleaned = _replace_case_insensitive_literals(cleaned, known_names)
    cleaned = _replace_case_insensitive_literals(cleaned, email_to_person)

    # Sweep remaining PANs
    def _pan_repl(match: re.Match[str]) -> str:
        token, bin_val, last4 = vault.tokenise_pan(match.group(0))
        return f"{token} (BIN {bin_val}, last4 {last4})"

    cleaned = _PAN_TEXT_RE.sub(_pan_repl, cleaned)

    # Sweep remaining emails
    def _email_repl(match: re.Match[str]) -> str:
        raw_email = match.group(0).lower()
        if raw_email.endswith("@pseudonym.invalid") or (
            raw_email.startswith("support@merchant-") and raw_email.endswith(".example")
        ):
            return raw_email
        return email_to_person.get(raw_email) or vault.tokenise_email(raw_email)

    cleaned = _EMAIL_RE.sub(_email_repl, cleaned)

    # Sweep remaining phones
    cleaned = _PHONE_RE.sub(lambda m: vault.tokenise_phone(m.group(0)), cleaned)

    # Sweep remaining IPv4 addresses
    def _ip_repl(match: re.Match[str]) -> str:
        candidate = match.group(0)
        try:
            ipaddress.IPv4Address(candidate)
        except ValueError:
            return candidate
        ip_tok, _ = vault.tokenise_ip(candidate)
        return ip_tok

    cleaned = _IPV4_RE.sub(_ip_repl, cleaned)

    # Replace header label "X-Origin-IP:" with "X-Origin-IP-Token:" for clarity
    cleaned = re.sub(r"^X-Origin-IP:", "X-Origin-IP-Token:", cleaned, flags=re.MULTILINE)
    return cleaned, events


def mask_raw_bundle(bundle: RawIngestionBundle, vault: TokenVault) -> MaskedIngestionBundle:
    """Mask and tokenise an entire RawIngestionBundle before persistence or indexing."""
    known_names, email_to_person, known_addresses = _register_known_entities(bundle, vault)
    security_events: list[SecurityEvent] = []

    masked_txns: list[MaskedTransaction] = []
    for txn in bundle.transactions:
        # CVV and expiry are intentionally ignored/dropped here.
        card_token, bin_val, last4 = vault.tokenise_pan(txn.pan) if txn.pan else ("", "", "")
        payment_token = ""
        if txn.upi_id:
            payment_token = vault.tokenise_upi(txn.upi_id)
        elif txn.wallet_id:
            payment_token = vault.tokenise_wallet(txn.wallet_id)

        customer_token = (
            vault.tokenise_person(txn.customer_name) if txn.customer_name else txn.customer_id
        )
        ip_token, subnet_token = vault.tokenise_ip(txn.ip_address) if txn.ip_address else ("", "")

        masked_txns.append(
            MaskedTransaction(
                txn_id=txn.txn_id,
                timestamp_utc=txn.timestamp_utc,
                amount_inr=txn.amount_inr,
                payment_method=txn.payment_method,
                card_token=card_token,
                bin=bin_val,
                last4=last4,
                payment_token=payment_token,
                customer_id=txn.customer_id,
                customer_token=customer_token,
                merchant_id=txn.merchant_id,
                device_id=txn.device_id,
                ip_token=ip_token,
                subnet_token=subnet_token,
                fraud_score=txn.fraud_score,
                reason_codes=[],
                gt_fraud=bool(txn.gt_ring_id),
                gt_ring_id=txn.gt_ring_id,
            )
        )

    masked_logs: list[MaskedDeviceLog] = []
    for log in bundle.device_logs:
        ip_token, subnet_token = vault.tokenise_ip(log.ip_address)
        masked_logs.append(
            MaskedDeviceLog(
                ts=log.ts,
                device_id=log.device_id,
                fingerprint=vault.mask_fingerprint(log.fingerprint) if log.fingerprint else "",
                ip_token=ip_token,
                subnet_token=subnet_token,
                event=log.event,
                customer_id=log.customer_id,
                txn_id=log.txn_id,
            )
        )

    masked_cbs: list[MaskedChargeback] = []
    for cb in bundle.chargebacks:
        card_token, bin_val, last4 = vault.tokenise_pan(cb.pan) if cb.pan else ("", "", "")
        cardholder_token = (
            vault.tokenise_person(cb.cardholder_name) if cb.cardholder_name else ""
        )
        masked_cbs.append(
            MaskedChargeback(
                dispute_id=cb.dispute_id,
                txn_id=cb.txn_id,
                network=cb.network,
                card_token=card_token,
                bin=bin_val,
                last4=last4,
                cardholder_token=cardholder_token,
                reason_code=cb.reason_code,
                reason_desc=cb.reason_desc,
                amount_inr=cb.amount_inr,
                received_at=cb.received_at,
                due_at=cb.due_at,
                status=cb.status,
                evidence_refs=cb.evidence_refs,
            )
        )

    masked_docs: list[MaskedDocument] = []
    for doc in bundle.documents:
        masked_body, doc_events = mask_text(
            doc.text,
            vault=vault,
            known_names=known_names,
            email_to_person=email_to_person,
            known_addresses=known_addresses,
            source=doc.doc_id,
        )
        security_events.extend(doc_events)
        injection_events = detect_prompt_injection(doc)
        security_events.extend(injection_events)

        masked_meta: dict[str, str] = {}
        for key, val in doc.metadata.items():
            if key == "x_origin_ip" and val:
                ip_tok, subnet_tok = vault.tokenise_ip(val)
                masked_meta["x_origin_ip_token"] = ip_tok
                masked_meta["x_origin_subnet_token"] = subnet_tok
            elif key == "from" and val:
                masked_val, _ = mask_text(
                    f"From: {val}",
                    vault=vault,
                    known_names=known_names,
                    email_to_person=email_to_person,
                    known_addresses=known_addresses,
                    source=doc.doc_id,
                )
                masked_meta["from"] = masked_val.removeprefix("From: ").strip()
            else:
                masked_meta[key] = val

        masked_docs.append(
            MaskedDocument(
                doc_id=doc.doc_id,
                doc_type=doc.doc_type,
                source_path=doc.source_path,
                extraction_method=doc.extraction_method,
                text=masked_body,
                metadata=masked_meta,
                untrusted_data=doc.untrusted_data,
                secrets_redacted_count=sum(1 for e in doc_events if e.event_type == "SECRET_DETECTED"),
            )
        )

    return MaskedIngestionBundle(
        transactions=masked_txns,
        device_logs=masked_logs,
        chargebacks=masked_cbs,
        documents=masked_docs,
        security_events=security_events,
    )
