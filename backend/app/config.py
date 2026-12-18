"""Application configuration loaded from AranPay/.env."""

from functools import lru_cache
from pathlib import Path

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[2]
ENV_FILE = PROJECT_ROOT / ".env"

_PLACEHOLDER_SECRETS = frozenset(
    {
        "",
        "your_openai_api_key_here",
        "your_langsmith_api_key_here",
    }
)


def is_api_key_configured(api_key: str) -> bool:
    """Return True when an API key is non-empty and not a template placeholder."""
    cleaned = api_key.strip()
    return bool(cleaned) and cleaned not in _PLACEHOLDER_SECRETS


class Settings(BaseSettings):
    """Typed runtime settings with secret fields wrapped in SecretStr."""

    model_config = SettingsConfigDict(
        env_file=str(ENV_FILE),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "AranPay Fraud & Dispute Operations Copilot"
    app_version: str = "0.1.0"

    openai_api_key: SecretStr = SecretStr("")
    openai_model: str = "gpt-6-luna"
    openai_embedding_model: str = "text-embedding-3-small"
    openai_base_url: str = ""
    openai_timeout_seconds: float = Field(default=20.0, gt=0.0)
    openai_max_retries: int = Field(default=2, ge=0)
    openai_embedding_dimensions: int = Field(default=1536, gt=0)

    ai_daily_budget_usd: float = Field(default=0.0, ge=0.0)
    ai_session_budget_usd: float = Field(default=0.0, ge=0.0)
    ai_estimated_call_reserve_usd: float = Field(default=0.02, ge=0.0)
    ai_unknown_model_reserve_usd: float = Field(default=0.0, ge=0.0)
    ai_block_unknown_pricing_under_budget: bool = True
    ai_pricing_json: str = ""

    langsmith_tracing: bool = False
    langsmith_api_key: SecretStr = SecretStr("")
    langsmith_project: str = "aranpay-copilot"
    langsmith_endpoint: str = "https://api.smith.langchain.com"

    auth_signing_secret: SecretStr = SecretStr("aranpay-dev-session-secret")
    vault_hmac_key: SecretStr = SecretStr("aranpay-dev-vault-key")

    db_path: Path = PROJECT_ROOT / "data" / "aranpay.db"
    vault_db_path: Path = PROJECT_ROOT / "data" / "vault.db"
    ingestion_poll_interval_seconds: float = Field(default=300.0, gt=0.0)
    ingestion_stability_seconds: float = Field(default=2.0, ge=0.0)

    @property
    def openai_configured(self) -> bool:
        return is_api_key_configured(self.openai_api_key.get_secret_value())

    @property
    def langsmith_configured(self) -> bool:
        return self.langsmith_tracing and is_api_key_configured(
            self.langsmith_api_key.get_secret_value()
        )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached application settings."""
    return Settings()
