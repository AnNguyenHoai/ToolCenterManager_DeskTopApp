"""Headless remote client primitives for CenterManager."""
from centermanager.client.auth import AuthClient, KeyringTokenStore, SessionExpired
from centermanager.client.backend import RemoteBackend
from centermanager.client.permissions import RemotePermissionService
from centermanager.client.proxy import RemoteServiceProxy, RpcManifest
from centermanager.client.transport import (
    HTTPTransport,
    RemoteHTTPError,
    ServerUnavailable,
    WriteOutcomeUnknown,
)

__all__ = [
    "AuthClient", "HTTPTransport", "KeyringTokenStore", "RemoteBackend",
    "RemoteHTTPError", "RemotePermissionService", "RemoteServiceProxy", "RpcManifest",
    "ServerUnavailable", "SessionExpired", "WriteOutcomeUnknown",
]
