"""FastAPI entrypoint for the AranPay Copilot backend."""

import asyncio
import sqlite3
from collections.abc import AsyncIterator, Iterable
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from app.api import AuthService, PrincipalRecord, governance_router, ops_router
from app.approvals import ApprovalService
from app.config import Settings, get_settings
from app.copilot import CopilotService
from app.gateway import AIGateway
from app.ingestion.worker import IngestionWorker
from app.search import EmbeddingProvider, HybridSearchService, OpenAIEmbeddingProvider
from app.security.vault import TokenVault
from app.store import OperationalRepository, connect_db, init_operational_schema


class HealthResponse(BaseModel):
    status: str
    service: str
    version: str
    llm_model: str
    embedding_model: str
    llm_configured: bool
    langsmith_tracing: bool
    sqlite_fts5_available: bool
    sqlite_vec_available: bool


def _check_sqlite_capabilities() -> tuple[bool, bool]:
    """Check FTS5 and sqlite-vec support in the current Python runtime."""
    conn = sqlite3.connect(":memory:")
    try:
        fts5_ok = any(
            "ENABLE_FTS5" in row[0] for row in conn.execute("PRAGMA compile_options").fetchall()
        )
        vec_ok = False
        try:
            import sqlite_vec

            conn.enable_load_extension(True)
            sqlite_vec.load(conn)
            conn.enable_load_extension(False)
            vec_ok = True
        except (ImportError, sqlite3.Error, OSError):
            vec_ok = False
        return fts5_ok, vec_ok
    finally:
        conn.close()


def create_app(
    *,
    settings: Settings | None = None,
    db_path: Path | str | None = None,
    vault_db_path: Path | str | None = None,
    principals: dict[str, PrincipalRecord] | None = None,
    chat_model: object | None = None,
    embedding_provider: EmbeddingProvider | None = None,
    forbidden_values: Iterable[str] = (),
    enable_ingestion_worker: bool = False,
) -> FastAPI:
    """Create and configure the FastAPI application and service dependencies."""
    active_settings = settings or get_settings()
    target_db = db_path if db_path is not None else active_settings.db_path
    target_vault = vault_db_path if vault_db_path is not None else active_settings.vault_db_path

    conn = connect_db(target_db, load_vec=True)
    init_operational_schema(conn)
    _, vec_available = _check_sqlite_capabilities()

    repo = OperationalRepository(conn, vector_enabled=vec_available)
    vault = TokenVault(
        target_vault,
        hmac_key=active_settings.vault_hmac_key.get_secret_value(),
    )
    gateway = AIGateway(
        settings=active_settings,
        repo=repo,
        forbidden_values=forbidden_values,
    )
    active_embed = (
        embedding_provider
        if embedding_provider is not None
        else (OpenAIEmbeddingProvider(gateway=gateway) if active_settings.openai_configured else None)
    )
    search_service = HybridSearchService(
        repo,
        embedding_provider=active_embed,
        forbidden_values=forbidden_values,
    )
    approval_service = ApprovalService(repo, vault=vault)
    copilot_service = CopilotService(
        repo=repo,
        gateway=gateway,
        search_service=search_service,
        approval_service=approval_service,
        vault=vault,
        forbidden_values=forbidden_values,
    )
    auth_service = AuthService(
        signing_secret=active_settings.auth_signing_secret.get_secret_value(),
        principals=principals,
    )

    ingestion_worker = None
    if enable_ingestion_worker and str(target_db) != ":memory:":
        worker_settings = active_settings.model_copy(
            update={"db_path": Path(target_db), "vault_db_path": Path(target_vault)}
        )
        ingestion_worker = IngestionWorker(worker_settings)

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        worker_task: asyncio.Task[None] | None = None
        if ingestion_worker is not None:
            worker_task = asyncio.create_task(
                ingestion_worker.run(),
                name="aranpay-ingestion-poller",
            )
        try:
            yield
        finally:
            if ingestion_worker is not None and worker_task is not None:
                ingestion_worker.stop()
                await worker_task
            vault.close()
            conn.close()

    app = FastAPI(
        title=active_settings.app_name,
        version=active_settings.app_version,
        lifespan=lifespan,
    )
    app.state.settings = active_settings
    app.state.conn = conn
    app.state.repo = repo
    app.state.vault = vault
    app.state.gateway = gateway
    app.state.search_service = search_service
    app.state.approval_service = approval_service
    app.state.copilot_service = copilot_service
    app.state.auth_service = auth_service
    app.state.chat_model_override = chat_model

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.get("/api/health", response_model=HealthResponse, tags=["system"])
    def health() -> HealthResponse:
        fts5_ok, vec_ok = _check_sqlite_capabilities()
        return HealthResponse(
            status="ok",
            service=active_settings.app_name,
            version=active_settings.app_version,
            llm_model=active_settings.openai_model,
            embedding_model=active_settings.openai_embedding_model,
            llm_configured=active_settings.openai_configured,
            langsmith_tracing=active_settings.langsmith_tracing,
            sqlite_fts5_available=fts5_ok,
            sqlite_vec_available=vec_ok,
        )

    app.include_router(ops_router)
    app.include_router(governance_router)
    return app


app = create_app(enable_ingestion_worker=True)
