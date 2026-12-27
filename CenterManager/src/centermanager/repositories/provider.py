"""Repository dependency boundary for application services."""
from __future__ import annotations
from typing import Protocol
from sqlalchemy.orm import Session
from centermanager.repositories.admin_data_reset_repository import AdminDataResetRepository
from centermanager.repositories.audit_log_repository import AuditLogRepository
from centermanager.repositories.attendance_repository import AttendanceRepository
from centermanager.repositories.class_timeline_repository import ClassTimelineRepository
from centermanager.repositories.enrollment_repository import EnrollmentRepository
from centermanager.repositories.enrollment_freeze_repository import EnrollmentFreezeRepository
from centermanager.repositories.enrollment_transfer_repository import EnrollmentTransferRepository
from centermanager.repositories.tuition_adjustment_repository import TuitionAdjustmentRepository
from centermanager.repositories.session_repository import SessionRepository
from centermanager.repositories.session_note_repository import SessionNoteRepository
from centermanager.repositories.employee_repository import EmployeeRepository
from centermanager.repositories.employee_schedule_repository import EmployeeScheduleRepository
from centermanager.repositories.employee_work_registration_period_repository import EmployeeWorkRegistrationPeriodRepository
from centermanager.repositories.employee_work_registration_repository import EmployeeWorkRegistrationRepository
from centermanager.repositories.employee_document_repository import EmployeeDocumentRepository
from centermanager.repositories.class_repository import ClassRepository
from centermanager.repositories.student_repository import StudentRepository
from centermanager.repositories.assessment_repository import AssessmentRepository
from centermanager.repositories.report_repository import ReportRepository
from centermanager.repositories.expense_repository import ExpenseRepository
from centermanager.repositories.finance_attachment_repository import FinanceAttachmentRepository
from centermanager.repositories.expense_timeline_repository import ExpenseTimelineRepository
from centermanager.repositories.income_repository import IncomeRepository
from centermanager.repositories.teacher_repository import TeacherRepository
from centermanager.repositories.teacher_assignment_repository import TeacherAssignmentRepository
from centermanager.repositories.teacher_document_repository import TeacherDocumentRepository
from centermanager.repositories.teacher_timeline_repository import TeacherTimelineRepository
from centermanager.repositories.note_repository import NoteRepository
from centermanager.repositories.user_repository import UserRepository
from centermanager.repositories.role_repository import RoleRepository
from centermanager.repositories.permission_repository import PermissionRepository
from centermanager.repositories.employee_working_time_repository import EmployeeWorkingTimeRepository
from centermanager.repositories.parent_repository import ParentRepository
from centermanager.repositories.document_repository import DocumentRepository
from centermanager.repositories.student_highlight_repository import StudentHighlightRepository
from centermanager.repositories.finance_period_repository import FinancePeriodRepository
from centermanager.repositories.financial_settlement_repository import FinancialSettlementRepository
from centermanager.repositories.wallet_transfer_repository import WalletTransferRepository
from centermanager.repositories.timeline_repository import TimelineRepository

class RepositoryProvider(Protocol):
    """Application-facing factory for persistence adapters."""
    def admin_data_resets(self, session: Session) -> AdminDataResetRepository: ...
    def audit_logs(self, session: Session) -> AuditLogRepository: ...
    def class_timeline(self, session: Session) -> ClassTimelineRepository: ...
    def attendance(self, session: Session) -> AttendanceRepository: ...
    def enrollments(self, session: Session) -> EnrollmentRepository: ...
    def enrollment_freezes(self, session: Session) -> EnrollmentFreezeRepository: ...
    def enrollment_transfers(self, session: Session) -> EnrollmentTransferRepository: ...
    def tuition_adjustments(self, session: Session) -> TuitionAdjustmentRepository: ...
    def sessions(self, session: Session) -> SessionRepository: ...
    def session_notes(self, session: Session) -> SessionNoteRepository: ...
    def employees(self, session: Session) -> EmployeeRepository: ...
    def users(self, session: Session) -> UserRepository: ...
    def roles(self, session: Session) -> RoleRepository: ...
    def permissions(self, session: Session) -> PermissionRepository: ...
    def employee_schedules(self, session: Session) -> EmployeeScheduleRepository: ...
    def employee_work_registration_periods(self, session: Session) -> EmployeeWorkRegistrationPeriodRepository: ...
    def employee_work_registrations(self, session: Session) -> EmployeeWorkRegistrationRepository: ...
    def employee_working_times(self, session: Session) -> EmployeeWorkingTimeRepository: ...
    def employee_documents(self, session: Session) -> EmployeeDocumentRepository: ...
    def classes(self, session: Session) -> ClassRepository: ...
    def students(self, session: Session) -> StudentRepository: ...
    def assessments(self, session: Session) -> AssessmentRepository: ...
    def reports(self, session: Session) -> ReportRepository: ...
    def expenses(self, session: Session) -> ExpenseRepository: ...
    def finance_attachments(self, session: Session) -> FinanceAttachmentRepository: ...
    def expense_timeline(self, session: Session) -> ExpenseTimelineRepository: ...
    def incomes(self, session: Session) -> IncomeRepository: ...
    def teachers(self, session: Session) -> TeacherRepository: ...
    def teacher_assignments(self, session: Session) -> TeacherAssignmentRepository: ...
    def teacher_documents(self, session: Session) -> TeacherDocumentRepository: ...
    def teacher_timeline(self, session: Session) -> TeacherTimelineRepository: ...
    def notes(self, session: Session) -> NoteRepository: ...
    def parents(self, session: Session) -> ParentRepository: ...
    def documents(self, session: Session) -> DocumentRepository: ...
    def student_highlights(self, session: Session) -> StudentHighlightRepository: ...
    def finance_periods(self, session: Session) -> FinancePeriodRepository: ...
    def financial_settlements(self, session: Session) -> FinancialSettlementRepository: ...

    def wallet_transfers(self, session: Session) -> WalletTransferRepository: ...
    def timeline(self, session: Session) -> TimelineRepository: ...

class SqlAlchemyRepositoryProvider:
    """Production repository provider backed by SQLAlchemy repositories."""
    def admin_data_resets(self, session: Session) -> AdminDataResetRepository: return AdminDataResetRepository(session)
    def audit_logs(self, session: Session) -> AuditLogRepository: return AuditLogRepository(session)
    def class_timeline(self, session: Session) -> ClassTimelineRepository: return ClassTimelineRepository(session)
    def attendance(self, session: Session) -> AttendanceRepository: return AttendanceRepository(session)
    def enrollments(self, session: Session) -> EnrollmentRepository: return EnrollmentRepository(session)
    def enrollment_freezes(self, session: Session) -> EnrollmentFreezeRepository: return EnrollmentFreezeRepository(session)
    def enrollment_transfers(self, session: Session) -> EnrollmentTransferRepository: return EnrollmentTransferRepository(session)
    def tuition_adjustments(self, session: Session) -> TuitionAdjustmentRepository: return TuitionAdjustmentRepository(session)
    def sessions(self, session: Session) -> SessionRepository: return SessionRepository(session)
    def session_notes(self, session: Session) -> SessionNoteRepository: return SessionNoteRepository(session)
    def employees(self, session: Session) -> EmployeeRepository: return EmployeeRepository(session)
    def users(self, session: Session) -> UserRepository: return UserRepository(session)
    def roles(self, session: Session) -> RoleRepository: return RoleRepository(session)
    def permissions(self, session: Session) -> PermissionRepository: return PermissionRepository(session)
    def employee_schedules(self, session: Session) -> EmployeeScheduleRepository: return EmployeeScheduleRepository(session)
    def employee_work_registration_periods(self, session: Session) -> EmployeeWorkRegistrationPeriodRepository: return EmployeeWorkRegistrationPeriodRepository(session)
    def employee_work_registrations(self, session: Session) -> EmployeeWorkRegistrationRepository: return EmployeeWorkRegistrationRepository(session)
    def employee_working_times(self, session: Session) -> EmployeeWorkingTimeRepository: return EmployeeWorkingTimeRepository(session)
    def employee_documents(self, session: Session) -> EmployeeDocumentRepository: return EmployeeDocumentRepository(session)
    def classes(self, session: Session) -> ClassRepository: return ClassRepository(session)
    def students(self, session: Session) -> StudentRepository: return StudentRepository(session)
    def assessments(self, session: Session) -> AssessmentRepository: return AssessmentRepository(session)
    def reports(self, session: Session) -> ReportRepository: return ReportRepository(session)
    def expenses(self, session: Session) -> ExpenseRepository: return ExpenseRepository(session)
    def finance_attachments(self, session: Session) -> FinanceAttachmentRepository: return FinanceAttachmentRepository(session)
    def expense_timeline(self, session: Session) -> ExpenseTimelineRepository: return ExpenseTimelineRepository(session)
    def incomes(self, session: Session) -> IncomeRepository: return IncomeRepository(session)
    def teachers(self, session: Session) -> TeacherRepository: return TeacherRepository(session)
    def teacher_assignments(self, session: Session) -> TeacherAssignmentRepository: return TeacherAssignmentRepository(session)
    def teacher_documents(self, session: Session) -> TeacherDocumentRepository: return TeacherDocumentRepository(session)
    def teacher_timeline(self, session: Session) -> TeacherTimelineRepository: return TeacherTimelineRepository(session)
    def notes(self, session: Session) -> NoteRepository: return NoteRepository(session)
    def parents(self, session: Session) -> ParentRepository: return ParentRepository(session)
    def documents(self, session: Session) -> DocumentRepository: return DocumentRepository(session)
    def student_highlights(self, session: Session) -> StudentHighlightRepository: return StudentHighlightRepository(session)
    def finance_periods(self, session: Session) -> FinancePeriodRepository: return FinancePeriodRepository(session)
    def financial_settlements(self, session: Session) -> FinancialSettlementRepository: return FinancialSettlementRepository(session)

    def wallet_transfers(self, session: Session) -> WalletTransferRepository: return WalletTransferRepository(session)
    def timeline(self, session: Session) -> TimelineRepository: return TimelineRepository(session)

def create_default_repository_provider() -> RepositoryProvider:
    """Create the production provider for legacy callers during migration."""
    return SqlAlchemyRepositoryProvider()
