"""Manifest-gated dynamic proxy for read-only remote services."""
from __future__ import annotations

from centermanager.client.auth import AuthClient
from centermanager.client.transport import RemoteHTTPError
from centermanager.wire import decode, decode_exception, encode


class RemoteServiceProxy:
    """Expose only manifest-listed methods and forward typed calls over RPC."""

    def __init__(self, service_name: str, auth: AuthClient) -> None:
        if not isinstance(service_name, str) or not service_name:
            raise ValueError("service_name is required.")
        self._service_name = service_name
        self._auth = auth
        response = auth.request("GET", "/api/v1/rpc/manifest")
        if response.status_code != 200:
            raise RemoteHTTPError(
                response.status_code, "Unable to load RPC manifest."
            )
        manifest = response.json()
        if not isinstance(manifest, dict):
            raise ValueError("Server returned an invalid RPC manifest.")
        methods = manifest.get("methods")
        if not isinstance(methods, list) or any(
            not isinstance(item, str) for item in methods
        ):
            raise ValueError("Server returned an invalid RPC manifest.")
        prefix = service_name + "."
        self._methods = frozenset(
            item[len(prefix):]
            for item in methods
            if item.startswith(prefix) and item[len(prefix):]
        )

    def __getattr__(self, method_name: str):
        if method_name.startswith("_") or method_name not in self._methods:
            raise AttributeError(
                f"{self._service_name}.{method_name} is not available remotely."
            )

        def invoke(*args, **kwargs):
            response = self._auth.request(
                "POST",
                "/api/v1/rpc",
                json={
                    "service": self._service_name,
                    "method": method_name,
                    "args": encode(tuple(args)),
                    "kwargs": encode(kwargs),
                },
            )
            try:
                payload = response.json()
            except ValueError as exc:
                raise RemoteHTTPError(
                    response.status_code, "Server returned invalid JSON."
                ) from exc

            if not isinstance(payload, dict):
                raise RemoteHTTPError(
                    response.status_code,
                    "Server returned an invalid RPC response.",
                )

            if response.status_code == 200:
                if "result" not in payload:
                    raise RemoteHTTPError(
                        500, "Server response omitted the RPC result."
                    )
                return decode(payload["result"], allow_import=True)

            error = payload.get("error")
            if isinstance(error, dict) and isinstance(error.get("type"), str):
                error_type = error["type"]
                if "." not in error_type:
                    raise RemoteHTTPError(response.status_code, error_type)
                raise decode_exception(error, allow_import=True)
            raise RemoteHTTPError(
                response.status_code, "Remote RPC request failed."
            )

        return invoke
