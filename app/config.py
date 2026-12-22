from functools import lru_cache

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "sqlite:///./packintel.db"

    # n8n integration
    n8n_webhook_url: str = "http://localhost:5678/webhook/competitive-analysis"
    n8n_webhook_secret: SecretStr
    n8n_callback_secret: SecretStr
    callback_base_url: str = "http://localhost:8000"
    llm_model: str = "claude-sonnet-5-5"
    analysis_timeout_minutes: int = 15

    # Gmail OAuth
    google_client_id: str = ""
    google_client_secret: SecretStr = SecretStr("")
    google_redirect_uri: str = "http://localhost:8000/oauth/google/callback"

    # Crypto
    token_encryption_key: SecretStr
    state_signing_key: SecretStr


@lru_cache
def get_settings() -> Settings:
    return Settings()
