"""Environment-backed settings for the CenterManager application server."""

from __future__ import annotations

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Server configuration; secrets are mandatory and never defaulted."""

    model_config = SettingsConfigDict(
        env_prefix="CM_SERVER_",
        env_file=None,
        extra="ignore",
    )

    database_url: SecretStr = Field(min_length=1)
    jwt_secret: SecretStr = Field(min_length=32)
    min_client_version: str = "0.0.0"
