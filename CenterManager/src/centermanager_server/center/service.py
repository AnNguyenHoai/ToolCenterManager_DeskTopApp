"""Read and change the center's settings."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime, timezone as utc_zone

from sqlalchemy.orm import sessionmaker

from centermanager.repositories.allocation_lock import AllocationLock, lock_allocation
from centermanager.services.audit_service import AuditService
from centermanager.services.configuration_service import (
    ConfigurationService,
    ConfigurationValidationError,
    validate_system_information,
)
from centermanager_server.center.models import CenterSettings

_ROW_ID = 1
_STORED = tuple(key for key in ConfigurationService.SYSTEM_DEFAULTS if key != "timezone")


class CenterSettingsService:
    """The "system" part of ConfigurationService, stored once for the center.

    The time zone is shown but belongs to the server (``CM_SERVER_TIMEZONE``).
    The answers also carry ``updated_at``, None until the settings are first saved,
    for the caller to name the version its form shows.
    """

    def __init__(self, session_factory: sessionmaker, *, timezone: str) -> None:
        self._session_factory = session_factory
        self._timezone = timezone
        self._audit_service = AuditService(session_factory)

    def load(self) -> dict[str, str | datetime | None]:
        with self._session_factory() as db:
            return self._answer(db.get(CenterSettings, _ROW_ID))

    def save(self, values: Mapping[str, str]) -> dict[str, str | datetime | None]:
        """Change the given fields and return all of them."""
        given = self._checked(values)
        with self._session_factory.begin() as db:
            lock_allocation(db, AllocationLock.CENTER_SETTINGS)
            row = db.get(CenterSettings, _ROW_ID)
            old = self._values(row)
            new = {**old, **given}
            errors = validate_system_information(new)
            if errors:
                raise ConfigurationValidationError(errors)
            changed = {key: {"old": old[key], "new": new[key]} for key in new if new[key] != old[key]}
            if not changed:
                return self._answer(row)
            if row is None:
                row = CenterSettings(id=_ROW_ID)
                db.add(row)
            for key in _STORED:
                setattr(row, key, new[key])
            row.updated_at = datetime.now(utc_zone.utc)
            self._audit_service.record_in_session(
                db, "CENTER_SETTINGS_UPDATED", "system", "center_settings", _ROW_ID,
                details=changed,
            )
        return self._answer(row)

    def _answer(self, row: CenterSettings | None) -> dict[str, str | datetime | None]:
        return {**self._values(row), "updated_at": None if row is None else row.updated_at}

    def _values(self, row: CenterSettings | None) -> dict[str, str]:
        defaults = ConfigurationService.SYSTEM_DEFAULTS
        return {
            key: self._timezone if key == "timezone"
            else defaults[key] if row is None else getattr(row, key)
            for key in defaults
        }

    def _checked(self, values: Mapping[str, str]) -> dict[str, str]:
        if not isinstance(values, Mapping):
            raise TypeError("Settings must be a set of named values.")
        errors, given = {}, {}
        for key, value in values.items():
            if key not in ConfigurationService.SYSTEM_DEFAULTS:
                errors[key] = "This setting does not exist on the server."
            elif not isinstance(value, str):
                errors[key] = "The value must be text."
            else:
                given[key] = value.strip()
        if given.get("timezone", self._timezone) != self._timezone:
            errors["timezone"] = "The time zone is set on the server and cannot be changed here."
        if errors:
            raise ConfigurationValidationError(errors)
        if "currency" in given:
            given["currency"] = given["currency"].upper()
        return given


__all__ = ["CenterSettingsService"]
