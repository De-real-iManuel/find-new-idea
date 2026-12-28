from functools import lru_cache

from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_prefix="FNI_", extra="ignore")

    database_url: str = "sqlite:///./data/fni.db"
    log_level: str = "INFO"
    log_json: bool = True
    cors_origins: list[str] = ["http://localhost:3000"]
    # Optional single shared token. When set, all /api requests need "Authorization: Bearer <token>".
    api_token: str | None = None
    run_migrations_on_startup: bool = True

    # GitHub: unauthenticated by default. Set GITHUB_TOKEN to raise limits (60/h -> 5000/h).
    github_token: str | None = Field(default=None, validation_alias="GITHUB_TOKEN")
    github_api_base: str = "https://api.github.com"

    # HTTP fetching
    http_timeout_seconds: float = 20.0
    max_fetch_bytes: int = 2_000_000
    max_upload_bytes: int = 10_000_000
    max_redirects: int = 5
    user_agent: str = "FNI-Research/0.1 (personal research tool)"
    respect_robots_txt: bool = True
    allow_private_hosts: bool = False  # SSRF guard override; tests/local dev only

    # LLM. "mock" is a deterministic rule-based extractor that needs no key. "openai" targets any
    # OpenAI-compatible /chat/completions endpoint (OpenAI, OpenRouter, local servers).
    llm_provider: str = "mock"
    llm_base_url: str = "https://api.openai.com/v1"
    llm_model: str = "gpt-4o-mini"
    llm_api_key: str | None = Field(default=None, validation_alias=AliasChoices("FNI_LLM_API_KEY", "OPENAI_API_KEY"))
    llm_timeout_seconds: float = 60.0
    llm_max_retries: int = 2
    llm_max_input_chars: int = 12000

    # Telegram export import
    telegram_retention_days: int = 7
    telegram_redact_wallet_addresses: bool = True
    max_export_bytes: int = 50_000_000
    purge_interval_seconds: int = 3600

    # Rate limiting for external hosts (requests per second, burst)
    rate_limit_default_rps: float = 1.0
    rate_limit_github_rps: float = 0.5
    rate_limit_burst: int = 3


@lru_cache
def get_settings() -> Settings:
    return Settings()
