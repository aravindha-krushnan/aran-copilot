"""Background polling for new raw and pre-masked data bundles."""

import asyncio
import hashlib
import logging
import time
from collections.abc import Callable
from pathlib import Path

from app.config import Settings
from app.ingestion.pipeline import run_masking_pipeline
from app.scoring.service import run_scoring_on_db
from app.search import (
    EmbeddingUnavailableError,
    VectorSearchUnavailableError,
    build_search_service,
)
from app.store.db import connect_db
from app.store.loader import seed_from_masked_dir
from app.store.repository import OperationalRepository, utc_now_iso
from app.store.schema import init_operational_schema

logger = logging.getLogger(__name__)

_CHECKPOINT_SCHEMA = """
CREATE TABLE IF NOT EXISTS ingestion_checkpoints (
    source TEXT PRIMARY KEY CHECK (source IN ('raw', 'masked')),
    fingerprint TEXT NOT NULL,
    processed_at TEXT NOT NULL
)
"""
_TEMP_SUFFIXES = frozenset({".part", ".swp", ".tmp"})


def fingerprint_directory(directory: Path) -> str | None:
    """Hash relative paths and contents; return None when no input files are present."""
    if not directory.is_dir():
        return None

    files = [
        path
        for path in sorted(directory.rglob("*"))
        if path.is_file() and path.suffix.lower() not in _TEMP_SUFFIXES
    ]
    if not files:
        return None

    digest = hashlib.sha256()
    for path in files:
        relative_path = path.relative_to(directory).as_posix().encode("utf-8")
        digest.update(len(relative_path).to_bytes(8, "big"))
        digest.update(relative_path)
        with path.open("rb") as handle:
            while chunk := handle.read(1024 * 1024):
                digest.update(chunk)
    return digest.hexdigest()


def _stable_fingerprint(directory: Path, stability_seconds: float) -> str | None:
    """Ignore an input tree while it changes, so partial writes are not imported."""
    before = fingerprint_directory(directory)
    if before is None or stability_seconds == 0:
        return before
    time.sleep(stability_seconds)
    after = fingerprint_directory(directory)
    return after if before == after else None


class IngestionWorker:
    """Poll raw and masked directories, persisting a checkpoint after successful loads."""

    def __init__(
        self,
        settings: Settings,
        *,
        raw_dir: Path | None = None,
        masked_dir: Path | None = None,
        poll_interval_seconds: float | None = None,
        stability_seconds: float | None = None,
        masking_runner: Callable[..., object] | None = None,
        store_loader: Callable[..., object] | None = None,
        scoring_runner: Callable[..., object] | None = None,
        vector_index_sync: Callable[[], object] | None = None,
    ) -> None:
        data_dir = settings.db_path.parent
        self._settings = settings
        self._db_path = settings.db_path
        self._vault_db_path = settings.vault_db_path
        self._raw_dir = raw_dir or data_dir / "raw"
        self._masked_dir = masked_dir or data_dir / "masked"
        self._poll_interval_seconds = (
            poll_interval_seconds
            if poll_interval_seconds is not None
            else settings.ingestion_poll_interval_seconds
        )
        self._stability_seconds = (
            stability_seconds
            if stability_seconds is not None
            else settings.ingestion_stability_seconds
        )
        self._masking_runner = masking_runner or run_masking_pipeline
        self._store_loader = store_loader or seed_from_masked_dir
        self._scoring_runner = scoring_runner or run_scoring_on_db
        self._vector_index_sync = vector_index_sync or self._sync_vector_index
        self._stop_event: asyncio.Event | None = None

    async def run(self) -> None:
        """Run an initial poll, then poll at the configured interval until stopped."""
        self._stop_event = asyncio.Event()
        logger.info(
            "Starting ingestion poller: raw=%s masked=%s interval=%ss",
            self._raw_dir,
            self._masked_dir,
            self._poll_interval_seconds,
        )
        while not self._stop_event.is_set():
            try:
                await asyncio.to_thread(self.poll_once)
            except Exception:
                logger.exception("Ingestion poll failed; it will retry on the next interval.")

            try:
                await asyncio.wait_for(
                    self._stop_event.wait(), timeout=self._poll_interval_seconds
                )
            except TimeoutError:
                pass

    def stop(self) -> None:
        """Request a graceful stop after the active polling cycle finishes."""
        if self._stop_event is not None:
            self._stop_event.set()

    def poll_once(self) -> None:
        """Import changed bundles, score new records, and retry outstanding vector syncs."""
        raw_fingerprint = _stable_fingerprint(self._raw_dir, self._stability_seconds)
        masked_fingerprint = _stable_fingerprint(self._masked_dir, self._stability_seconds)
        checkpoints = self._load_checkpoints()

        raw_changed = bool(raw_fingerprint and raw_fingerprint != checkpoints.get("raw"))
        masked_changed = bool(
            masked_fingerprint and masked_fingerprint != checkpoints.get("masked")
        )

        if raw_changed:
            self._masking_runner(
                self._raw_dir,
                self._masked_dir,
                self._vault_db_path,
            )
            masked_before_load = fingerprint_directory(self._masked_dir)
            self._store_loader(self._db_path, self._masked_dir)
            self._scoring_runner(self._db_path)

            checkpoints["raw"] = raw_fingerprint
            masked_after_load = fingerprint_directory(self._masked_dir)
            if masked_before_load == masked_after_load and masked_after_load:
                checkpoints["masked"] = masked_after_load
            self._save_checkpoints(checkpoints)
            logger.info("Imported changed raw data from %s.", self._raw_dir)
        elif masked_changed:
            self._store_loader(self._db_path, self._masked_dir)
            self._scoring_runner(self._db_path)
            masked_after_load = fingerprint_directory(self._masked_dir)
            if masked_after_load == masked_fingerprint:
                checkpoints["masked"] = masked_fingerprint
                self._save_checkpoints(checkpoints)
            logger.info("Imported changed masked data from %s.", self._masked_dir)

        # Index sync is idempotent and runs each cycle so a prior provider outage is retried.
        self._vector_index_sync()

    def _load_checkpoints(self) -> dict[str, str]:
        conn = connect_db(self._db_path)
        try:
            conn.execute(_CHECKPOINT_SCHEMA)
            conn.commit()
            rows = conn.execute(
                "SELECT source, fingerprint FROM ingestion_checkpoints"
            ).fetchall()
            return {str(row["source"]): str(row["fingerprint"]) for row in rows}
        finally:
            conn.close()

    def _save_checkpoints(self, checkpoints: dict[str, str]) -> None:
        conn = connect_db(self._db_path)
        try:
            conn.execute(_CHECKPOINT_SCHEMA)
            with conn:
                for source, fingerprint in checkpoints.items():
                    if source not in {"raw", "masked"}:
                        continue
                    conn.execute(
                        """
                        INSERT INTO ingestion_checkpoints (source, fingerprint, processed_at)
                        VALUES (?, ?, ?)
                        ON CONFLICT(source) DO UPDATE SET
                            fingerprint = excluded.fingerprint,
                            processed_at = excluded.processed_at
                        """,
                        (source, fingerprint, utc_now_iso()),
                    )
        finally:
            conn.close()

    def _sync_vector_index(self) -> None:
        if not self._settings.openai_configured:
            return

        conn = connect_db(self._db_path, load_vec=True)
        try:
            init_operational_schema(conn)
            repo = OperationalRepository(conn, vector_enabled=True)
            if not repo.is_vector_available():
                return
            service = build_search_service(repo, settings=self._settings)
            try:
                summary = service.sync_index()
            except (EmbeddingUnavailableError, VectorSearchUnavailableError) as exc:
                logger.warning("Vector index sync deferred: %s", exc)
                return
            logger.info(
                "Vector index sync complete: indexed=%s metadata_updated=%s skipped=%s deleted=%s",
                summary.indexed,
                summary.metadata_updated,
                summary.skipped,
                summary.deleted,
            )
        finally:
            conn.close()
