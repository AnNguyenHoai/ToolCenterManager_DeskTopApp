"""The server with access tokens that live for two seconds instead of 15 minutes."""

from datetime import timedelta

from centermanager_server.app import create_app
from centermanager_server.auth import tokens

tokens._ACCESS_TOKEN_LIFETIME = timedelta(seconds=2)

__all__ = ["create_app"]
