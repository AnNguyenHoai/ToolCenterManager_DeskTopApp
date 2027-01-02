from __future__ import annotations

import logging
from collections.abc import Generator
from typing import Any, Callable, Optional

from centermanager.core.current_user import get_current_user
from centermanager.ui.background_action import run_at_once

logger = logging.getLogger(__name__)


def log_ui_exception(
    logger_obj: logging.Logger,
    *,
    operation: str,
    exc: BaseException,
    employee_id: Optional[int] = None,
    record_id: Optional[int] = None,
    capability: Optional[str] = None,
    **context: Any,
) -> None:
    """Log one Employee Workspace UI failure with structured operational context."""
    user = get_current_user()
    logger_obj.exception(
        "[EMPLOYEE_WORKSPACE_ERROR] operation=%s user_id=%s employee_id=%s "
        "record_id=%s capability=%s exception_type=%s exception=%s context=%s",
        operation,
        getattr(user, "id", None),
        employee_id,
        record_id,
        capability,
        type(exc).__name__,
        exc,
        context or None,
    )


def execute_ui_operation(
    *,
    logger_obj: logging.Logger,
    operation: str,
    action: Callable[[], Any],
    on_error: Callable[[Exception], None],
    employee_id: Optional[int] = None,
    record_id: Optional[int] = None,
    capability: Optional[str] = None,
    **context: Any,
) -> bool:
    """Execute a UI operation and guarantee a logged exception before UI handling."""
    steps = ui_operation(
        logger_obj=logger_obj, operation=operation, action=action, on_error=on_error,
        employee_id=employee_id, record_id=record_id, capability=capability, **context,
    )
    return run_at_once(steps)


def ui_operation(
    *,
    logger_obj: logging.Logger,
    operation: str,
    action: Callable[[], Any],
    on_error: Callable[[Exception], None],
    employee_id: Optional[int] = None,
    record_id: Optional[int] = None,
    capability: Optional[str] = None,
    **context: Any,
) -> Generator[Callable[[], Any], Any, bool]:
    """``execute_ui_operation`` for a handler ``in_background``: ``yield from`` it.

    ``action`` is only the service calls. What follows a success comes after it.
    """
    try:
        yield action
        return True
    except Exception as exc:
        log_ui_exception(
            logger_obj,
            operation=operation,
            exc=exc,
            employee_id=employee_id,
            record_id=record_id,
            capability=capability,
            **context,
        )
        on_error(exc)
        return False
