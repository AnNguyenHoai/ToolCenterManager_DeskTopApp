"""Headless remote client primitives for CenterManager."""
from centermanager.client.auth import (
    AuthClient,
    MemoryTokenStore,
    SessionExpired,
    forget_stored_session,
)
from centermanager.client.backend import PreparedSession, RemoteBackend
from centermanager.client.changes import ChangePoller
from centermanager.client.collaboration import RemoteCollaborationAdapter
from centermanager.client.export_services import (
    RemoteExpenseService,
    RemoteIncomeService,
    RemoteMonthlyAttendanceExceptionService,
    RemoteSessionReportService,
    RemoteStudentExportService,
    RemoteStudentImportService,
    RemoteStudentReportService,
    RemoteWalletTransferService,
)
from centermanager.client.file_services import (
    RemoteEmployeeDocumentService,
    RemoteFinanceAttachmentService,
    RemoteStudentDocumentService,
    RemoteStudentService,
    RemoteTeacherDocumentService,
)
from centermanager.client.permissions import RemotePermissionService
from centermanager.client.proxy import CallObserver, RemoteServiceProxy, RpcManifest
from centermanager.client.transport import (
    HTTPTransport,
    RemoteHTTPError,
    ServerUnavailable,
    WriteOutcomeUnknown,
)

__all__ = [
    "AuthClient", "CallObserver", "ChangePoller", "HTTPTransport", "MemoryTokenStore",
    "PreparedSession", "RemoteBackend", "forget_stored_session",
    "RemoteCollaborationAdapter", "RemoteEmployeeDocumentService",
    "RemoteFinanceAttachmentService", "RemoteStudentDocumentService", "RemoteStudentService",
    "RemoteTeacherDocumentService",
    "RemoteExpenseService", "RemoteIncomeService", "RemoteMonthlyAttendanceExceptionService",
    "RemoteSessionReportService", "RemoteStudentExportService", "RemoteStudentImportService",
    "RemoteStudentReportService", "RemoteWalletTransferService",
    "RemoteHTTPError", "RemotePermissionService", "RemoteServiceProxy", "RpcManifest",
    "ServerUnavailable", "SessionExpired", "WriteOutcomeUnknown",
]
