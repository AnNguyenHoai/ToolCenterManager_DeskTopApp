"""The address of the server as a person types it, and whether a server answers there."""
from __future__ import annotations

import enum
import socket
import ssl
from urllib.parse import urlsplit, urlunsplit

import httpx

from centermanager.client.transport import HTTPTransport, require_secure_url

HEALTH_PATH = "/api/v1/health"


class ServerProblem(enum.Enum):
    """Why an address cannot be used."""

    NOT_FOUND = "not_found"
    NO_CONNECTION = "no_connection"
    TIMEOUT = "timeout"
    BAD_CERTIFICATE = "bad_certificate"
    NOT_CENTERMANAGER = "not_centermanager"
    SERVER_FAILING = "server_failing"


class ServerCheckError(RuntimeError):
    """The check of a server failed for the reason in ``problem``."""

    def __init__(self, problem: ServerProblem) -> None:
        self.problem = problem
        super().__init__(problem.value)


def parse_server_address(text: str) -> str:
    """The URL for ``app.example.com`` or ``https://app.example.com/``.

    Raises ValueError for anything that HTTPTransport would not use.
    """
    address = text.strip()
    if any(character.isspace() for character in address):
        raise ValueError("The address contains a space.")
    if "://" not in address:
        address = f"https://{address}"
    parts = urlsplit(address)
    url = urlunsplit(parts._replace(netloc=parts.netloc.lower())).rstrip("/")
    require_secure_url(url)
    if not parts.hostname or parts.port == 0:  # reading the port also checks it
        raise ValueError("The address has no host or an invalid port.")
    try:
        httpx.URL(url)
    except httpx.InvalidURL as exc:
        raise ValueError("The address is not a valid URL.") from exc
    return url


def server_display_name(server_url: str) -> str:
    return urlsplit(server_url).netloc


def check_server(
    server_url: str, client_version: str, *, client: httpx.Client | None = None
) -> None:
    """Return if a working CenterManager server answers, else raise ServerCheckError.

    It can take as long as the timeouts of HTTPTransport, so not on the GUI thread.
    """
    transport = HTTPTransport(server_url, client_version, client=client)
    try:
        response = transport.request("GET", HEALTH_PATH)
    except httpx.TimeoutException as exc:
        raise ServerCheckError(ServerProblem.TIMEOUT) from exc
    except httpx.HTTPError as exc:
        raise ServerCheckError(_connection_problem(exc)) from exc
    finally:
        transport.close()
    if response.status_code >= 500:
        raise ServerCheckError(ServerProblem.SERVER_FAILING)
    try:
        content = response.json()
    except ValueError:
        content = None
    if (
        response.status_code != 200
        or not isinstance(content, dict)
        or (content.get("status"), content.get("db")) != ("ok", "ok")
    ):
        raise ServerCheckError(ServerProblem.NOT_CENTERMANAGER)


def _connection_problem(error: BaseException) -> ServerProblem:
    """httpx keeps what the operating system said only as the cause of its error."""
    seen: BaseException | None = error
    while seen is not None:
        if isinstance(seen, ssl.SSLError):
            return ServerProblem.BAD_CERTIFICATE
        if isinstance(seen, socket.gaierror):
            return ServerProblem.NOT_FOUND
        seen = seen.__cause__ or seen.__context__
    return ServerProblem.NO_CONNECTION


__all__ = [
    "HEALTH_PATH", "ServerCheckError", "ServerProblem", "check_server",
    "parse_server_address", "server_display_name",
]
