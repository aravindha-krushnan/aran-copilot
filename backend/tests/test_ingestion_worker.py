"""Tests for the backend's incremental ingestion poller."""

import asyncio
import threading
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.ingestion.worker import IngestionWorker
from app.main import create_app


def _settings(tmp_path: Path) -> Settings:
    return Settings(
        db_path=tmp_path / "aranpay.db",
        vault_db_path=tmp_path / "vault.db",
        openai_api_key="",
    )


def test_raw_changes_are_masked_loaded_and_checkpointed_once(tmp_path: Path) -> None:
    raw_dir = tmp_path / "raw"
    masked_dir = tmp_path / "masked"
    raw_dir.mkdir()
    (raw_dir / "transactions.csv").write_text("revision-1", encoding="utf-8")
    calls: list[str] = []

    def mask(raw: Path, masked: Path, vault: Path) -> None:
        calls.append("mask")
        masked.mkdir(parents=True, exist_ok=True)
        (masked / "transactions.csv").write_text(
            (raw / "transactions.csv").read_text(encoding="utf-8"),
            encoding="utf-8",
        )

    def load(db_path: Path, masked: Path) -> None:
        calls.append("load")

    def score(db_path: Path) -> None:
        calls.append("score")

    def sync_vectors() -> None:
        calls.append("vectors")

    worker = IngestionWorker(
        _settings(tmp_path),
        raw_dir=raw_dir,
        masked_dir=masked_dir,
        stability_seconds=0,
        masking_runner=mask,
        store_loader=load,
        scoring_runner=score,
        vector_index_sync=sync_vectors,
    )

    worker.poll_once()
    worker.poll_once()
    assert calls == ["mask", "load", "score", "vectors", "vectors"]

    (raw_dir / "transactions.csv").write_text("revision-2", encoding="utf-8")
    worker.poll_once()
    assert calls[-4:] == ["mask", "load", "score", "vectors"]
    assert calls.count("load") == 2


def test_changed_masked_bundle_is_loaded_without_raw_input(tmp_path: Path) -> None:
    raw_dir = tmp_path / "raw"
    masked_dir = tmp_path / "masked"
    raw_dir.mkdir()
    masked_dir.mkdir()
    masked_file = masked_dir / "transactions.csv"
    masked_file.write_text("masked-revision-1", encoding="utf-8")
    calls: list[str] = []

    worker = IngestionWorker(
        _settings(tmp_path),
        raw_dir=raw_dir,
        masked_dir=masked_dir,
        stability_seconds=0,
        masking_runner=lambda *_args: calls.append("mask"),
        store_loader=lambda *_args: calls.append("load"),
        scoring_runner=lambda *_args: calls.append("score"),
        vector_index_sync=lambda: calls.append("vectors"),
    )

    worker.poll_once()
    worker.poll_once()
    assert calls == ["load", "score", "vectors", "vectors"]

    masked_file.write_text("masked-revision-2", encoding="utf-8")
    worker.poll_once()
    assert calls[-3:] == ["load", "score", "vectors"]
    assert calls.count("load") == 2


def test_failed_import_is_retried_instead_of_checkpointed(tmp_path: Path) -> None:
    raw_dir = tmp_path / "raw"
    masked_dir = tmp_path / "masked"
    raw_dir.mkdir()
    (raw_dir / "transactions.csv").write_text("revision-1", encoding="utf-8")
    load_attempts = 0

    def mask(_raw: Path, masked: Path, _vault: Path) -> None:
        masked.mkdir(parents=True, exist_ok=True)
        (masked / "transactions.csv").write_text("masked", encoding="utf-8")

    def load(_db_path: Path, _masked: Path) -> None:
        nonlocal load_attempts
        load_attempts += 1
        if load_attempts == 1:
            raise RuntimeError("temporary database error")

    worker = IngestionWorker(
        _settings(tmp_path),
        raw_dir=raw_dir,
        masked_dir=masked_dir,
        stability_seconds=0,
        masking_runner=mask,
        store_loader=load,
        scoring_runner=lambda *_args: None,
        vector_index_sync=lambda: None,
    )

    with pytest.raises(RuntimeError, match="temporary database error"):
        worker.poll_once()
    worker.poll_once()
    assert load_attempts == 2


def test_backend_lifespan_starts_and_stops_ingestion_worker(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import app.main as main_module

    workers: list[object] = []

    class StubWorker:
        def __init__(self, settings: Settings) -> None:
            self.started = threading.Event()
            self._stop_event = asyncio.Event()
            workers.append(self)

        async def run(self) -> None:
            self.started.set()
            await self._stop_event.wait()

        def stop(self) -> None:
            self._stop_event.set()

    monkeypatch.setattr(main_module, "IngestionWorker", StubWorker)
    app = create_app(
        settings=_settings(tmp_path),
        enable_ingestion_worker=True,
    )

    with TestClient(app):
        assert len(workers) == 1
        worker = workers[0]
        assert isinstance(worker, StubWorker)
        assert worker.started.wait(timeout=2)

    assert worker._stop_event.is_set()
