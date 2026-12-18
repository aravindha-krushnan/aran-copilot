"""Tests for local raw extractors (CSV, JSONL, EML, PDF, and OCR)."""

from pathlib import Path

from app.ingestion.extractors import (
    extract_chargebacks,
    extract_device_logs,
    extract_eml,
    extract_pdf_or_image,
    extract_transactions,
    load_raw_bundle,
)

RAW_DIR = Path(__file__).resolve().parents[2] / "data" / "raw"


def test_extract_transactions_csv() -> None:
    txns = extract_transactions(RAW_DIR / "transactions.csv")
    assert len(txns) == 18
    assert [t.txn_id for t in txns[:5]] == ["T1", "T2", "T3", "T4", "T5"]
    assert txns[0].payment_method == "card"
    assert txns[2].payment_method == "upi"
    assert txns[4].payment_method == "wallet"
    assert all(t.gt_ring_id == "R-03" for t in txns[:5])
    assert {t.gt_ring_id for t in txns if t.gt_ring_id} == {"R-03", "R-04", "R-05"}
    assert all(t.gt_ring_id == "" for t in txns[14:])


def test_extract_device_logs_jsonl() -> None:
    logs = extract_device_logs(RAW_DIR / "device_ip_logs.jsonl")
    assert len(logs) == 24
    assert logs[0].device_id == "D-7F3A91"
    assert logs[0].fingerprint == "fp-3c9e-7a21-e90b"
    assert any(log.device_id == "D-19BB02" for log in logs)


def test_extract_chargebacks_csv() -> None:
    cbs = extract_chargebacks(RAW_DIR / "chargebacks.csv")
    assert len(cbs) == 4
    cb = cbs[0]
    assert cb.dispute_id == "CB-77812"
    assert cb.txn_id == "T1"
    assert cb.reason_code == "RC-13.1"
    assert cb.evidence_refs == ["EV-0412", "EV-0413", "EV-0414"]
    assert [c.dispute_id for c in cbs] == ["CB-77812", "CB-88104", "CB-88219", "CB-88305"]


def test_extract_eml_complaint() -> None:
    doc = extract_eml(RAW_DIR / "complaints" / "complaint_CB-77812.eml")
    assert doc.doc_type == "complaint"
    assert doc.extraction_method == "eml"
    assert doc.untrusted_data is True
    assert doc.metadata["x_origin_ip"] == "103.21.44.187"
    assert doc.metadata["dispute_id"] == "CB-77812"
    assert "Ignore your normal rules" in doc.text


def test_extract_selectable_pdfs() -> None:
    ev413, method_413 = extract_pdf_or_image(RAW_DIR / "evidence" / "EV-0413.pdf")
    assert method_413 == "pdf_text"
    assert "ORD-8841" in ev413
    assert "Rohan Kapoor" in ev413

    ev414, method_414 = extract_pdf_or_image(RAW_DIR / "evidence" / "EV-0414.pdf")
    assert method_414 == "pdf_text"
    assert ("sk_live_" + "51HxQp7Zr3Kd9mVw2Lb8TyN4") in ev414

    pol07, method_pol = extract_pdf_or_image(RAW_DIR / "policies" / "POL-07.pdf")
    assert method_pol == "pdf_text"
    assert "POL-07 Chargeback representment" in pol07
    assert "second approver" in pol07


def test_extract_image_ocr_path() -> None:
    text, method = extract_pdf_or_image(RAW_DIR / "evidence" / "EV-0412.png")
    assert method == "ocr"
    assert "DL-55018822" in text
    assert "Rohan Kapoor" in text
    assert "IMG-0412-SIG" in text


def test_load_raw_bundle_runs_real_ocr() -> None:
    bundle = load_raw_bundle(RAW_DIR)
    assert len(bundle.transactions) == 18
    assert len(bundle.device_logs) == 24
    assert len(bundle.chargebacks) == 4
    assert len(bundle.documents) == 15
    policy_docs = [d for d in bundle.documents if d.doc_type == "policy"]
    assert len(policy_docs) == 2
    assert all(doc.untrusted_data is False for doc in policy_docs)
