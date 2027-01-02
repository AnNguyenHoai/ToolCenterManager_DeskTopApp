"""HTTPS transport for the headless remote client."""
from collections.abc import Mapping
from pathlib import Path
from urllib.parse import urlsplit

import httpx

from centermanager.client.progress import report_progress

# A server that does not even accept the connection is not going to answer.
_CONNECT_TIMEOUT = 5.0
# httpx closes an unused connection after 5 seconds, which is as often as ChangePoller
# asks: most clicks of the user would first wait for a new TLS handshake.
_KEEP_UNUSED_CONNECTION = 60.0


class RemoteHTTPError(RuntimeError):
    """An HTTP response from the remote service was unsuccessful."""

    def __init__(self, status_code: int, detail: str = "Remote request failed."):
        self.status_code = status_code
        super().__init__(detail)


class ServerUnavailable(RemoteHTTPError):
    """A transient transport or server failure; the session remains valid."""

    def __init__(
        self,
        detail: str = "Remote server is temporarily unavailable.",
        *,
        status_code: int | None = None,
    ):
        super().__init__(status_code or 503, detail)


class WriteOutcomeUnknown(RuntimeError):
    """A write was sent but its answer was lost, so the server may have saved it.

    Deliberately not a ServerUnavailable: code that retries after an outage
    must not send the write a second time.
    """

    def __init__(
        self,
        detail: str = (
            "Connection lost while saving. The change may already be saved; "
            "reload before trying again."
        ),
    ):
        super().__init__(detail)


# Error type of a 500 answer to a write that was saved but whose result could
# not be sent. Any other 500 means that the service itself failed.
WRITE_RESULT_LOST = "WRITE_RESULT_LOST"


def require_secure_url(server_url: str) -> None:
    """Raise ValueError unless this is an HTTPS address, or HTTP on this computer."""
    parsed = urlsplit(server_url)
    if parsed.scheme not in {"https", "http"} or not parsed.netloc:
        raise ValueError("server_url must be an absolute HTTPS URL.")
    if parsed.scheme != "https" and not (
        parsed.scheme == "http"
        and parsed.hostname in {"localhost", "127.0.0.1", "::1"}
    ):
        raise ValueError(
            "HTTPS is required except for localhost test servers."
        )
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError(
            "server_url must not contain credentials, query, or fragment."
        )


class HTTPTransport:
    """Perform authenticated HTTP requests with verified TLS."""

    def __init__(
        self,
        server_url: str,
        client_version: str,
        *,
        timeout: float = 15.0,
        client: httpx.Client | None = None,
    ):
        require_secure_url(server_url)
        self.server_url = server_url.rstrip("/")
        self._client = client or httpx.Client(
            base_url=self.server_url,
            timeout=httpx.Timeout(timeout, connect=min(timeout, _CONNECT_TIMEOUT)),
            limits=httpx.Limits(
                max_connections=100,
                max_keepalive_connections=20,
                keepalive_expiry=_KEEP_UNUSED_CONNECTION,
            ),
            verify=True,
            headers={"X-Client-Version": client_version},
        )
        if client is not None:
            self._client.headers.setdefault("X-Client-Version", client_version)

    def request(
        self,
        method: str,
        path: str,
        *,
        json: object = None,
        access_token: str | None = None,
        headers: Mapping[str, str] | None = None,
        save_to: Path | None = None,
        **options,
    ) -> httpx.Response:
        """``options`` go to httpx: a file needs ``files``, ``data`` and its own ``timeout``.

        With ``save_to`` the content of a 200 answer is written there while it arrives,
        and is not in the response, because it may be larger than the memory.
        """
        headers = dict(headers or {})
        if access_token:
            headers["Authorization"] = f"Bearer {access_token}"
        if save_to is None:
            return self._client.request(method, path, json=json, headers=headers, **options)
        with self._client.stream(method, path, json=json, headers=headers, **options) as response:
            if response.status_code != 200:
                response.read()
                return response
            with save_to.open("wb") as file:
                size = response.headers.get("content-length", "")
                for block in response.iter_bytes():
                    file.write(block)
                    if size.isdecimal():
                        report_progress(response.num_bytes_downloaded, int(size))
        return response

    def close(self) -> None:
        self._client.close()
