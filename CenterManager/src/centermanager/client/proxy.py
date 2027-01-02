"""Manifest-gated dynamic proxy for remote services."""
from __future__ import annotations

import logging
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Protocol

from centermanager.client.auth import AuthClient, SessionExpired
from centermanager.client.read_ahead import prepared_answer
from centermanager.client.transport import (
    WRITE_RESULT_LOST,
    RemoteHTTPError,
    ServerUnavailable,
    WriteOutcomeUnknown,
)
from centermanager.core.based_on import based_on_nothing, stated_versions
from centermanager.events.dispatcher import EventDispatcherProtocol
from centermanager.events.event import Event
from centermanager.wire import WireDecodeError, decode, decode_exception, encode

logger = logging.getLogger(__name__)


class CallObserver(Protocol):
    """Told about the outcome of every service call, in one place."""

    def may_send(self) -> bool:
        """False while a call would only wait for the same outage again."""
        ...

    def call_succeeded(self) -> None: ...
    def call_failed(self, error: Exception) -> None: ...


@dataclass(frozen=True)
class RpcManifest:
    """The methods the signed-in user may call, and which of them write."""

    methods: frozenset[str]
    access: Mapping[str, str]
    # How many reads the server answers in one request; 0 if it is older than that.
    batch_limit: int = 0

    @classmethod
    def load(cls, auth: AuthClient) -> RpcManifest:
        response = auth.request("GET", "/api/v1/rpc/manifest", writes=False)
        if response.status_code != 200:
            raise RemoteHTTPError(
                response.status_code, "Unable to load RPC manifest."
            )
        payload = response.json()
        if not isinstance(payload, dict):
            raise ValueError("Server returned an invalid RPC manifest.")
        methods, access = payload.get("methods"), payload.get("access", {})
        if (
            not isinstance(methods, list)
            or any(not isinstance(item, str) for item in methods)
            or not isinstance(access, dict)
        ):
            raise ValueError("Server returned an invalid RPC manifest.")
        limit = payload.get("batch_limit")
        return cls(frozenset(methods), access, limit if isinstance(limit, int) else 0)

    def is_write(self, name: str) -> bool:
        """Treat a method the server did not classify as a write."""
        return self.access.get(name) != "read"


class RemoteServiceProxy:
    """Expose only manifest-listed methods and forward typed calls over RPC."""

    def __init__(
        self,
        service_name: str,
        auth: AuthClient,
        *,
        manifest: Callable[[], RpcManifest] | None = None,
        event_dispatcher: EventDispatcherProtocol | None = None,
        observer: CallObserver | None = None,
    ) -> None:
        """Use the manifest shared by a RemoteBackend, or load one when alone."""
        if not isinstance(service_name, str) or not service_name:
            raise ValueError("service_name is required.")
        self._service_name = service_name
        self._auth = auth
        self._event_dispatcher = event_dispatcher
        self._observer = observer
        if manifest is None:
            own_manifest = RpcManifest.load(auth)
            manifest = lambda: own_manifest  # noqa: E731
        self._manifest = manifest

    def __getattr__(self, method_name: str):
        name = f"{self.__dict__.get('_service_name')}.{method_name}"
        if method_name.startswith("_"):
            raise AttributeError(f"{name} is not available remotely.")
        try:
            methods = self._manifest().methods
        except SessionExpired as exc:
            report_outcome(self._observer, exc)
            raise
        if name not in methods:
            raise AttributeError(f"{name} is not available remotely.")

        def invoke(*args, **kwargs):
            prepared = prepared_answer(
                self._service_name, method_name, args, kwargs,
                is_write=lambda: self._manifest().is_write(name),
            )
            if prepared is not None:
                # Its outcome was reported when it arrived.
                if prepared.error is not None:
                    raise prepared.error
                with based_on_nothing():
                    replay_events(self._event_dispatcher, prepared.events, name)
                return prepared.value
            try:
                result, events = call(args, kwargs)
            except Exception as exc:
                report_outcome(self._observer, exc)
                raise
            report_outcome(self._observer, None)
            with based_on_nothing():
                replay_events(self._event_dispatcher, events, name)
            return result

        def call(args: tuple, kwargs: dict) -> tuple[object, object]:
            if self._observer is not None and not self._observer.may_send():
                # Not sent, so also a write is certainly not saved.
                raise ServerUnavailable()
            writes = self._manifest().is_write(name)
            body = {
                "service": self._service_name,
                "method": method_name,
                "args": encode(tuple(args)),
                "kwargs": encode(kwargs),
            }
            versions = stated_versions() if writes else None
            if versions is not None:
                body["based_on"] = [
                    {"type": row.table, "id": row.id, "updated_at": row.updated_at.isoformat()}
                    for row in versions
                ]
            response = self._auth.request("POST", "/api/v1/rpc", json=body, writes=writes)
            if response.status_code != 200:
                raise remote_error(response)
            try:
                return read_answer(200, json_object(response))
            except (RemoteHTTPError, WireDecodeError) as exc:
                if writes:
                    # Success status: the change is saved, only its answer is not readable.
                    raise WriteOutcomeUnknown() from exc
                raise

        return invoke


def report_outcome(observer: CallObserver | None, error: Exception | None) -> None:
    if observer is None:
        return
    if error is None:
        observer.call_succeeded()
    else:
        observer.call_failed(error)


def replay_events(dispatcher: EventDispatcherProtocol | None, events: object, name: str) -> None:
    """Publish the server's events here; the data is saved, so never raise."""
    if dispatcher is None or not isinstance(events, list):
        return
    for encoded in events:
        try:
            event = decode(encoded, allow_import=True)
            if not isinstance(event, Event):
                raise WireDecodeError("Not a domain event.")
            dispatcher.publish(event)
        except Exception as exc:
            # The event carries personal data, so only its type is logged.
            event_type = encoded.get("$dc") if isinstance(encoded, dict) else None
            logger.warning(
                "Dropped an event of %s: type=%s error=%s", name, event_type, type(exc).__name__
            )


def json_object(response) -> dict:
    try:
        payload = response.json()
    except ValueError as exc:
        raise RemoteHTTPError(
            response.status_code, "Server returned invalid JSON."
        ) from exc
    if not isinstance(payload, dict):
        raise RemoteHTTPError(
            response.status_code, "Server returned an invalid RPC response."
        )
    return payload


def read_answer(status_code: int, payload: object) -> tuple[object, object]:
    """The result and the events of one call, or the error it answers with."""
    if not isinstance(payload, dict):
        raise RemoteHTTPError(status_code, "Server returned an invalid RPC response.")
    if status_code != 200:
        raise error_of(status_code, payload)
    if "result" not in payload:
        raise RemoteHTTPError(500, "Server response omitted the RPC result.")
    return decode(payload["result"], allow_import=True), payload.get("events")


def remote_error(response) -> Exception:
    return error_of(response.status_code, json_object(response))


def error_of(status_code: int, payload: dict) -> Exception:
    error = payload.get("error")
    if isinstance(error, dict) and isinstance(error.get("type"), str):
        error_type = error["type"]
        if error_type == WRITE_RESULT_LOST:
            return WriteOutcomeUnknown()
        if "." not in error_type:
            return RemoteHTTPError(status_code, error_type)
        return decode_exception(error, allow_import=True)
    return RemoteHTTPError(status_code, "Remote RPC request failed.")
