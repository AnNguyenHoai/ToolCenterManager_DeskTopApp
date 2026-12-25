"""Environment-backed settings for the CenterManager application server."""

from __future__ import annotations

from pathlib import Path
from zoneinfo import ZoneInfo

from pydantic import Field, SecretStr, field_validator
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
    # The volume of uploaded files; it must exist, so a missing mount is noticed.
    files_dir: Path
    min_client_version: str = "0.0.0"
    # The center's wall clock: "today" in every business rule and report.
    timezone: str = "Asia/Ho_Chi_Minh"

    @field_validator("files_dir")
    @classmethod
    def _absolute_folder(cls, value: Path) -> Path:
        if not value.is_absolute():
            raise ValueError("must be an absolute path")
        return value

    @field_validator("timezone")
    @classmethod
    def _known_timezone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except (KeyError, ValueError, OSError) as exc:
            raise ValueError("must be an IANA time zone, such as Asia/Ho_Chi_Minh") from exc
        return value
