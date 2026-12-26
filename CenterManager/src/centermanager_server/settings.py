"""Environment-backed settings for the CenterManager application server."""

from __future__ import annotations

import re
from functools import lru_cache
from ipaddress import IPv4Network, IPv6Network, ip_network
from pathlib import Path
from zoneinfo import ZoneInfo

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Server configuration; secrets are mandatory and never defaulted."""

    model_config = SettingsConfigDict(
        env_prefix="CM_SERVER_",
        env_file=None,
        extra="ignore",
        # A refused setting is reported in the log, which must not quote a secret.
        hide_input_in_errors=True,
    )

    database_url: SecretStr = Field(min_length=1)
    jwt_secret: SecretStr = Field(min_length=32)
    # The volume of uploaded files; it must exist, so a missing mount is noticed.
    files_dir: Path
    # Where the installation notes its last backups; without it nobody is warned.
    backup_status_dir: Path | None = None
    min_client_version: str = "0.0.0"
    # The center's wall clock: "today" in every business rule and report.
    timezone: str = "Asia/Ho_Chi_Minh"
    # Behind a proxy: whose word counts (addresses or CIDR ranges, separated by commas),
    # and the header in which it names the caller, such as CF-Connecting-IP.
    trusted_proxies: str = ""
    client_ip_header: str = ""
    # /docs, /redoc and /openapi.json describe the whole API; for development only.
    api_docs: bool = False

    def proxy_networks(self) -> tuple[IPv4Network | IPv6Network, ...]:
        return _networks(self.trusted_proxies)

    @field_validator("trusted_proxies")
    @classmethod
    def _known_networks(cls, value: str) -> str:
        try:
            _networks(value)
        except ValueError as exc:
            raise ValueError(
                "must be IP addresses or CIDR ranges, such as 172.30.0.2,10.0.0.0/8"
            ) from exc
        return value

    @field_validator("client_ip_header")
    @classmethod
    def _header_name(cls, value: str) -> str:
        value = value.strip()
        if not re.fullmatch(r"[A-Za-z0-9-]*", value):
            raise ValueError("must be the name of an HTTP header, such as CF-Connecting-IP")
        return value

    @model_validator(mode="after")
    def _proxy_and_header_together(self) -> Settings:
        # With only one of them everybody would silently share the proxy's address.
        if bool(self.proxy_networks()) != bool(self.client_ip_header):
            raise ValueError(
                "CM_SERVER_TRUSTED_PROXIES and CM_SERVER_CLIENT_IP_HEADER must be set together"
            )
        return self

    @field_validator("files_dir", "backup_status_dir")
    @classmethod
    def _absolute_folder(cls, value: Path | None) -> Path | None:
        if value is not None and not value.is_absolute():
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


@lru_cache(maxsize=8)
def _networks(value: str) -> tuple[IPv4Network | IPv6Network, ...]:
    return tuple(ip_network(part.strip()) for part in value.split(",") if part.strip())
