"""What may be done with each kind of attached file, and by whom (D-019).

The counterpart of ``RPC_METHODS`` and ``CHANGED_AREAS`` for the file endpoint. A
kind that is missing here does not exist for any client. Deleting is an RPC.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType

from centermanager.core.capabilities import Capability
from centermanager.core.data_areas import DataArea
from centermanager.core.stored_files import UPLOAD_SUFFIXES
from centermanager_server.rpc.registry import Requires, ServiceEnforced


@dataclass(frozen=True)
class FileKind:
    """The policy of one kind of file."""

    # Who may see the record the file belongs to. Without it every answer is the
    # one for a record that does not exist.
    view: Requires | ServiceEnforced
    # Any one of these also allows adding. Empty: the service decides per record.
    add: tuple[Capability, ...]
    # The areas of the tables an upload writes to (D-018).
    areas: frozenset[DataArea]
    suffixes: frozenset[str]
    # The longest type the record can keep; 0 if it has neither type nor description.
    type_length: int = 0


FILE_KINDS: Mapping[str, FileKind] = MappingProxyType({
    # Also in a closed period: a voucher changes no amount (D-009).
    "income_voucher": FileKind(
        view=Requires(Capability.FINANCE_VIEW),
        add=(Capability.FINANCE_INCOME_CREATE, Capability.FINANCE_INCOME_UPDATE),
        areas=frozenset({DataArea.FINANCE}),
        suffixes=UPLOAD_SUFFIXES["income_voucher"],
    ),
    "expense_voucher": FileKind(
        view=Requires(Capability.FINANCE_VIEW),
        add=(Capability.FINANCE_EXPENSE_CREATE, Capability.FINANCE_EXPENSE_UPDATE),
        areas=frozenset({DataArea.FINANCE}),
        suffixes=UPLOAD_SUFFIXES["expense_voucher"],
    ),
    "student_document": FileKind(
        view=Requires(Capability.STUDENT_VIEW),
        add=(Capability.STUDENT_UPDATE,),
        areas=frozenset({DataArea.STUDENTS}),
        suffixes=UPLOAD_SUFFIXES["student_document"],
        type_length=50,
    ),
    "student_photo": FileKind(
        view=Requires(Capability.STUDENT_VIEW),
        add=(Capability.STUDENT_UPDATE,),
        areas=frozenset({DataArea.STUDENTS}),
        suffixes=UPLOAD_SUFFIXES["student_photo"],
    ),
    "teacher_document": FileKind(
        view=Requires(Capability.TEACHER_VIEW),
        add=(Capability.TEACHER_UPDATE,),
        areas=frozenset({DataArea.TEACHERS}),
        suffixes=UPLOAD_SUFFIXES["teacher_document"],
        type_length=50,
    ),
    "employee_document": FileKind(
        view=ServiceEnforced(
            "Whoever may open the employee's profile. Adding needs employee.update with "
            "employee.view.all, or employee.update.self for the own profile; see "
            "ProfileScopedEmployeeDocumentService."
        ),
        add=(),
        areas=frozenset({DataArea.EMPLOYEES}),
        suffixes=UPLOAD_SUFFIXES["employee_document"],
        type_length=30,
    ),
})


__all__ = ["FILE_KINDS", "FileKind"]
