"""Local extractors for CSV, JSONL, EML, PDF, and image (RapidOCR) sources."""

import csv
import json
from email import policy as email_policy
from email.parser import BytesParser
from pathlib import Path
from typing import Literal

import pymupdf
from PIL import Image

from app.ingestion.models import (
    RawChargeback,
    RawDeviceLog,
    RawDocument,
    RawIngestionBundle,
    RawTransaction,
)
from app.ingestion.ocr import ocr_image

IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".tiff", ".tif"}


def extract_transactions(csv_path: Path) -> list[RawTransaction]:
    """Parse raw transactions CSV into pre-masking models."""
    with csv_path.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        rows: list[RawTransaction] = []
        for row in reader:
            score_raw = (row.get("fraud_score") or "").strip()
            rows.append(
                RawTransaction(
                    txn_id=row["txn_id"].strip(),
                    timestamp_utc=row["timestamp_utc"].strip(),
                    amount_inr=float(row["amount_inr"]),
                    payment_method=row["payment_method"].strip().lower(),  # type: ignore[arg-type]
                    pan=(row.get("pan") or "").strip(),
                    cvv=(row.get("cvv") or "").strip(),
                    expiry=(row.get("expiry") or "").strip(),
                    upi_id=(row.get("upi_id") or "").strip(),
                    wallet_id=(row.get("wallet_id") or "").strip(),
                    customer_id=row["customer_id"].strip(),
                    customer_name=(row.get("customer_name") or "").strip(),
                    customer_phone=(row.get("customer_phone") or "").strip(),
                    customer_email=(row.get("customer_email") or "").strip(),
                    merchant_id=row["merchant_id"].strip(),
                    device_id=(row.get("device_id") or "").strip(),
                    ip_address=(row.get("ip_address") or "").strip(),
                    fraud_score=float(score_raw) if score_raw else None,
                    gt_ring_id=(row.get("gt_ring_id") or "").strip(),
                )
            )
        return rows


def extract_device_logs(jsonl_path: Path) -> list[RawDeviceLog]:
    """Parse raw device and IP JSON lines."""
    logs: list[RawDeviceLog] = []
    with jsonl_path.open("r", encoding="utf-8") as handle:
        for line in handle:
            stripped = line.strip()
            if not stripped:
                continue
            payload = json.loads(stripped)
            logs.append(RawDeviceLog(**payload))
    return logs


def extract_chargebacks(csv_path: Path) -> list[RawChargeback]:
    """Parse raw card network chargeback CSV."""
    with csv_path.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        rows: list[RawChargeback] = []
        for row in reader:
            refs_raw = (row.get("evidence_refs") or "").strip()
            refs = [item.strip() for item in refs_raw.split("|") if item.strip()]
            rows.append(
                RawChargeback(
                    dispute_id=row["dispute_id"].strip(),
                    txn_id=row["txn_id"].strip(),
                    network=row["network"].strip(),
                    pan=(row.get("pan") or "").strip(),
                    cardholder_name=(row.get("cardholder_name") or "").strip(),
                    reason_code=row["reason_code"].strip(),
                    reason_desc=row["reason_desc"].strip(),
                    amount_inr=float(row["amount_inr"]),
                    received_at=row["received_at"].strip(),
                    due_at=row["due_at"].strip(),
                    status=row["status"].strip(),
                    evidence_refs=refs,
                )
            )
        return rows


def extract_eml(eml_path: Path) -> RawDocument:
    """Parse an EML customer complaint into headers, metadata, and text."""
    raw_bytes = eml_path.read_bytes()
    msg = BytesParser(policy=email_policy.default).parsebytes(raw_bytes)

    body_part = msg.get_body(preferencelist=("plain", "html"))
    body = body_part.get_content() if body_part else msg.get_payload(decode=True).decode("utf-8", errors="replace")

    headers = {
        "from": str(msg.get("From", "")).strip(),
        "to": str(msg.get("To", "")).strip(),
        "date": str(msg.get("Date", "")).strip(),
        "x_origin_ip": str(msg.get("X-Origin-IP", "")).strip(),
        "subject": str(msg.get("Subject", "")).strip(),
    }
    formatted = (
        f"From: {headers['from']}\n"
        f"To: {headers['to']}\n"
        f"Date: {headers['date']}\n"
        f"X-Origin-IP: {headers['x_origin_ip']}\n"
        f"Subject: {headers['subject']}\n\n"
        f"{body.strip()}"
    )

    stem = eml_path.stem
    dispute_ref = stem.replace("complaint_", "") if stem.startswith("complaint_") else stem
    headers["dispute_id"] = dispute_ref

    return RawDocument(
        doc_id=stem,
        doc_type="complaint",
        source_path=str(eml_path),
        extraction_method="eml",
        text=formatted.strip(),
        metadata=headers,
        untrusted_data=True,
    )


def extract_pdf_or_image(file_path: Path) -> tuple[str, Literal["pdf_text", "ocr"]]:
    """Extract text locally from a PDF (selectable text first, 300 DPI OCR fallback) or image."""
    ext = file_path.suffix.lower()

    if ext in IMAGE_EXTENSIONS:
        with Image.open(file_path) as image:
            text = ocr_image(image).strip()
        return text, "ocr"

    if ext == ".pdf":
        doc = pymupdf.open(file_path)
        pages: list[str] = []
        used_ocr = False
        try:
            for page in doc:
                text = page.get_text().strip()
                if text:
                    pages.append(text)
                else:
                    used_ocr = True
                    pix = page.get_pixmap(dpi=300)
                    image = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
                    pages.append(ocr_image(image).strip())
        finally:
            doc.close()
        return "\n".join(part for part in pages if part), ("ocr" if used_ocr else "pdf_text")

    raise ValueError(f"Unsupported file type for PDF/image extraction: {ext}")


def _load_document_folder(
    folder: Path,
    doc_type: Literal["evidence", "complaint", "policy"],
    untrusted_data: bool,
) -> list[RawDocument]:
    if not folder.exists():
        return []

    docs: list[RawDocument] = []
    for path in sorted(folder.iterdir()):
        if not path.is_file():
            continue
        ext = path.suffix.lower()
        if ext == ".eml":
            docs.append(extract_eml(path))
        elif ext in IMAGE_EXTENSIONS or ext == ".pdf":
            text, method = extract_pdf_or_image(path)
            docs.append(
                RawDocument(
                    doc_id=path.stem,
                    doc_type=doc_type,
                    source_path=str(path),
                    extraction_method=method,
                    text=text,
                    untrusted_data=untrusted_data,
                )
            )
        elif ext in {".txt", ".md"}:
            docs.append(
                RawDocument(
                    doc_id=path.stem,
                    doc_type=doc_type,
                    source_path=str(path),
                    extraction_method="text",
                    text=path.read_text(encoding="utf-8").strip(),
                    untrusted_data=untrusted_data,
                )
            )
    return docs


def load_raw_bundle(raw_dir: Path) -> RawIngestionBundle:
    """Load all raw sources from data/raw/ into an in-memory bundle."""
    txns_path = raw_dir / "transactions.csv"
    logs_path = raw_dir / "device_ip_logs.jsonl"
    cb_path = raw_dir / "chargebacks.csv"

    transactions = extract_transactions(txns_path) if txns_path.is_file() else []
    device_logs = extract_device_logs(logs_path) if logs_path.is_file() else []
    chargebacks = extract_chargebacks(cb_path) if cb_path.is_file() else []

    documents: list[RawDocument] = []
    documents.extend(_load_document_folder(raw_dir / "evidence", "evidence", untrusted_data=True))
    documents.extend(_load_document_folder(raw_dir / "complaints", "complaint", untrusted_data=True))
    documents.extend(_load_document_folder(raw_dir / "policies", "policy", untrusted_data=False))

    return RawIngestionBundle(
        transactions=transactions,
        device_logs=device_logs,
        chargebacks=chargebacks,
        documents=documents,
    )
