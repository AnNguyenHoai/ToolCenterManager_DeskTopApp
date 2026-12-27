"""``/api/v1/exports``: the filtered incomes or expenses with their vouchers, as a ZIP.

The one file the server makes itself, because the vouchers are here (TECH-110c).
"""

from __future__ import annotations

import json
import os
import time
from collections.abc import Callable, Mapping
from types import MappingProxyType
from typing import Annotated, BinaryIO

from anyio import CapacityLimiter, to_thread
from fastapi import Depends, FastAPI, Header, Response
from fastapi.responses import StreamingResponse

from centermanager.core.capabilities import Capability
from centermanager.core.current_user import CurrentUserContext
from centermanager.core.stored_files import StoredFileNotFoundError
from centermanager.models.user import User
from centermanager.services.permission_service import PermissionService
from centermanager.wire import decode as wire_decode
from centermanager_server.files.routes import FileCall, read_blocks
from centermanager_server.files.storage import FileStorage
from centermanager_server.rpc.arguments import bind_arguments, check_arguments
from centermanager_server.rpc.registry import Requires

# The service whose ``read_voucher_export`` finds the rows, and who may ask for them.
VOUCHER_EXPORTS: Mapping[str, tuple[str, Requires]] = MappingProxyType({
    "income_vouchers": ("IncomeService", Requires(Capability.FINANCE_VIEW)),
    "expense_vouchers": ("ExpenseService", Requires(Capability.FINANCE_VIEW)),
})
# Each reads up to gigabytes from the disk. The others wait, in no thread of the pool
# that answers all other requests.
_AT_ONCE = 2
# From the request to the first byte, the wait for the others included. The status is
# known only when the ZIP is complete, so nothing can be sent before, and Cloudflare
# gives up after 125 seconds (AD-09).
_SECONDS_TO_FIRST_BYTE = 90


def add_export_routes(
    app: FastAPI,
    *,
    services: Mapping[str, object],
    storage: FileStorage,
    permission_service: PermissionService,
    current_user: Callable,
    error_status: Callable[[Exception], int | None],
) -> None:
    builders: list[CapacityLimiter] = []

    def build(
        kind: str, user: User, filters_json: str, deadline: float
    ) -> tuple[BinaryIO, int]:
        with CurrentUserContext(user):
            if kind not in VOUCHER_EXPORTS:
                raise StoredFileNotFoundError()
            service_name, policy = VOUCHER_EXPORTS[kind]
            for capability in policy.capabilities:
                permission_service.require_permission(capability.value)
            read = services[service_name].read_voucher_export
            filters = _decode_filters(filters_json)
            check_arguments(bind_arguments(read, [], filters))
            stream = storage.build_vouchers(read(**filters), deadline)
        return stream, os.fstat(stream.fileno()).st_size

    @app.get("/api/v1/exports/{kind}")
    async def export(
        kind: str,
        user: User = Depends(current_user),
        # In a header and not in the URL, because a search text can be the name of a
        # student and every proxy logs the URL.
        x_export_filters: Annotated[str, Header(max_length=8192)] = "{}",
    ) -> Response:
        if not builders:  # it belongs to the running event loop
            builders.append(CapacityLimiter(_AT_ONCE))
        deadline = time.monotonic() + _SECONDS_TO_FIRST_BYTE
        call = FileCall("export", kind, user, error_status, VOUCHER_EXPORTS)
        with call.logged():
            try:
                stream, size = await to_thread.run_sync(
                    build, kind, user, x_export_filters, deadline, limiter=builders[0]
                )
            except Exception as exc:
                return call.refused(exc)
            return StreamingResponse(
                read_blocks(stream),
                media_type="application/zip",
                headers={
                    "Content-Length": str(size),
                    "X-Content-Type-Options": "nosniff",
                    "Cache-Control": "no-store",
                },
            )


def _decode_filters(filters_json: str) -> dict:
    """The filters by name; anything else is a ``ValueError``."""
    try:
        filters = wire_decode(json.loads(filters_json))
    except (RecursionError, ValueError) as exc:
        raise ValueError("The filters are malformed.") from exc
    if not isinstance(filters, dict) or not all(isinstance(name, str) for name in filters):
        raise ValueError("The filters must be an object.")
    return filters


__all__ = ["VOUCHER_EXPORTS", "add_export_routes"]
