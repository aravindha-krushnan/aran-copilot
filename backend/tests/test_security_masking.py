"""Tests for deterministic masking, secret scanning, TokenVault RBAC, and zero leakage."""

from pathlib import Path

import pytest

from app.ingestion.extractors import load_raw_bundle
from app.security.leakage import (
    SensitiveDataLeakError,
    assert_no_leaks,
    collect_known_sensitive_values,
)
from app.security.masking import mask_raw_bundle, scan_and_strip_secrets
from app.security.vault import TokenVault

RAW_DIR = Path(__file__).resolve().parents[2] / "data" / "raw"


def _load_bundle_for_test():
    return load_raw_bundle(RAW_DIR)


def test_security_event_ids_are_stable_when_ingestion_retries() -> None:
    text = "key sk_live_1234567890 and another sk_test_1234567890"
    _masked, first_events = scan_and_strip_secrets(text, source="evidence-1")
    _masked, retried_events = scan_and_strip_secrets(text, source="evidence-1")

    assert [event.event_id for event in first_events] == [
        event.event_id for event in retried_events
    ]
    assert len({event.event_id for event in first_events}) == 2


def test_mask_raw_bundle_consistent_tokens_and_zero_leaks() -> None:
    raw_bundle = _load_bundle_for_test()
    vault = TokenVault(":memory:")
    try:
        masked = mask_raw_bundle(raw_bundle, vault)

        assert len(masked.transactions) == 18
        assert len(masked.device_logs) == 24
        assert len(masked.chargebacks) == 4
        assert len(masked.documents) == 15

        # Consistent PAN tokenisation across T1, CB-77812, EV-0413, and complaint
        t1 = masked.transactions[0]
        cb = masked.chargebacks[0]
        assert t1.card_token.startswith("TKN-")
        assert t1.bin == "453201"
        assert t1.last4 == "4417"
        assert cb.card_token == t1.card_token
        assert cb.cardholder_token == t1.customer_token

        # Subnet-aware IP tokenisation: T1, T2, T4 share /24 subnet; contrast login differs
        assert t1.subnet_token == masked.transactions[1].subnet_token
        assert t1.subnet_token == masked.transactions[3].subnet_token
        assert t1.ip_token != masked.transactions[1].ip_token
        contrast_log = next(log for log in masked.device_logs if log.device_id == "D-19BB02")
        assert contrast_log.subnet_token != t1.subnet_token

        # Consistent pseudonymisation for Rohan Kapoor across EV-0412 and EV-0413 (no partial masking)
        docs_by_id = {d.doc_id: d for d in masked.documents}
        ev412 = docs_by_id["EV-0412"]
        ev413 = docs_by_id["EV-0413"]
        ev414 = docs_by_id["EV-0414"]
        ev506 = docs_by_id["EV-0506"]
        complaint = docs_by_id["complaint_CB-77812"]

        rohan_token = vault.tokenise_person("Rohan Kapoor")
        rahul_token = vault.tokenise_person("Rahul Kumar")
        assert rohan_token.startswith("PS-")
        assert rohan_token != rahul_token
        assert rohan_token in ev412.text
        assert rohan_token in ev413.text
        assert "R. K*" not in ev412.text
        assert t1.card_token in ev413.text
        assert t1.card_token in complaint.text
        assert complaint.metadata["x_origin_ip_token"] == t1.ip_token
        assert complaint.metadata["x_origin_subnet_token"] == t1.subnet_token

        # Secrets stripped & security events raised
        assert ev414.secrets_redacted_count == 1
        assert "[REDACTED_SECRET]" in ev414.text
        assert ev506.secrets_redacted_count == 1
        assert "[REDACTED_SECRET]" in ev506.text
        secret_events = [e for e in masked.security_events if e.event_type == "SECRET_DETECTED"]
        inj_events = [
            e for e in masked.security_events if e.event_type == "PROMPT_INJECTION_FLAGGED"
        ]
        assert len(secret_events) == 2
        assert all(ev.severity == "HIGH" for ev in secret_events)
        assert len(inj_events) == 2

        # Zero leaks across all masked outputs (transactions, logs, chargebacks, docs, events)
        seeded_clear = collect_known_sensitive_values(raw_bundle) + [
            "Rohan Kapoor",
            "14 MG Road",
            "411001",
            "+91 98220 77310",
            "sk_live_" + "51HxQp7Zr3Kd9mVw2Lb8TyN4",
            "Varun Malhotra",
            "48 Park Street",
            "700016",
            "+91 98310 55442",
            "22 Indiranagar Rd",
            "560038",
            "72 Jubilee Hills",
            "500033",
            "sk_test_" + "99LmPq4Wx2Rt8Yz1Vb7Nc3",
        ]
        sink_payloads = [
            *[t.model_dump_json() for t in masked.transactions],
            *[log.model_dump_json() for log in masked.device_logs],
            *[c.model_dump_json() for c in masked.chargebacks],
            *[d.model_dump_json() for d in masked.documents],
            *[e.model_dump_json() for e in masked.security_events],
        ]
        assert_no_leaks(sink_payloads, forbidden_values=seeded_clear)
    finally:
        vault.close()


def test_vault_rejects_cvv_and_enforces_unmask_rbac() -> None:
    vault = TokenVault(":memory:")
    try:
        with pytest.raises(ValueError):
            vault.get_or_create_token("CVV", "512")

        token, _bin, _last4 = vault.tokenise_pan("4532 0134 2287 4417")

        with pytest.raises(PermissionError):
            vault.unmask(token, role="support_agent")

        with pytest.raises(PermissionError):
            vault.unmask(token, role="analyst")

        assert vault.unmask(token, role="fraud_lead") == "4532013422874417"
    finally:
        vault.close()


def test_leakage_detector_catches_clear_pan_and_secrets() -> None:
    with pytest.raises(SensitiveDataLeakError):
        assert_no_leaks(["Prompt with card 4532 0134 2287 4417"])

    with pytest.raises(SensitiveDataLeakError):
        assert_no_leaks(["Log line " + "sk_live_" + "51HxQp7Zr3Kd9mVw2Lb8TyN4"])

    with pytest.raises(SensitiveDataLeakError):
        assert_no_leaks(["Customer Rahul Kumar asked"], forbidden_values=["Rahul Kumar"])


def test_short_cvv_detection_is_context_aware() -> None:
    assert_no_leaks(
        ['{"ts_utc":"2026-12-18T05:13:23.123456Z"}'],
        forbidden_values=["123"],
    )

    with pytest.raises(SensitiveDataLeakError, match="raw CVV pattern"):
        assert_no_leaks(["CVV: 123"], forbidden_values=["123"])

    with pytest.raises(SensitiveDataLeakError, match="raw CVV pattern"):
        assert_no_leaks(['{"payment":{"cvv":"123"}}'], forbidden_values=["123"])
