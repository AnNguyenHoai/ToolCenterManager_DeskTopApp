# -*- coding: utf-8 -*-
"""The words for roles, permissions and the audit trail. Stored values stay as they are."""
from __future__ import annotations

from typing import Optional

from centermanager.models.role import Role
from centermanager.models.user import User

_ROLES = {
    "admin": ("Administrator", "Quản trị viên", "Full system access", "Dùng được toàn bộ hệ thống"),
    "manager": (
        "Manager", "Quản lý", "Full access except settings and user management",
        "Dùng được tất cả, trừ cài đặt và quản lý tài khoản",
    ),
    "teacher": ("Teacher", "Giáo viên", "Teaching functions only", "Chỉ dùng phần dạy học"),
    "reception": (
        "Reception", "Lễ tân", "Student management only (no finance)",
        "Quản lý học sinh, không xem tài chính",
    ),
    "finance": ("Finance", "Tài chính", "Finance operations only", "Chỉ dùng phần tài chính"),
}


def role_text(role: Optional[Role]) -> str:
    """The name of a role. A name that somebody has given it stays."""
    if role is None:
        return "Chưa có vai trò"
    seeded = _ROLES.get(role.name)
    return seeded[1] if seeded and role.display_name == seeded[0] else role.display_name


def role_description(role: Role) -> str:
    seeded = _ROLES.get(role.name)
    text = role.description or ""
    return seeded[3] if seeded and text == seeded[2] else text


def user_state(user: User) -> str:
    if user.is_locked:
        return "Bị khóa"
    return "Đang dùng" if user.is_active else "Ngừng dùng"


_CATEGORIES = {
    "student": "Học sinh", "teacher": "Giáo viên", "class": "Lớp học", "enrollment": "Ghi danh",
    "tuition": "Học phí", "finance": "Tài chính", "report": "Báo cáo", "lesson": "Buổi học",
    "attendance": "Điểm danh", "employee": "Nhân viên", "schedule": "Lịch làm việc",
    "working_time": "Chấm công", "work_registration": "Đăng ký ca làm", "user": "Tài khoản",
    "role": "Vai trò", "setting": "Cài đặt", "audit": "Nhật ký", "backup": "Sao lưu",
    "system": "Hệ thống", "admin": "Quản trị", "other": "Khác",
}

_PERMISSIONS = {
    "class.teacher_assignment.manage": "Phân công giáo viên cho lớp",
    "employee.update.self": "Sửa hồ sơ của mình",
    "employee.view.all": "Xem hồ sơ mọi nhân viên",
    "employee.view.self": "Xem hồ sơ của mình",
    "enrollment.manage": "Ghi danh lại, chuyển lớp, bảo lưu",
    "finance.expense.create": "Thêm khoản chi",
    "finance.expense.delete": "Xóa khoản chi",
    "finance.expense.update": "Sửa khoản chi",
    "finance.income.create": "Thêm khoản thu",
    "finance.income.delete": "Xóa khoản thu",
    "finance.income.update": "Sửa khoản thu",
    "finance.period.manage": "Quản lý kỳ tài chính",
    "finance.period.view": "Xem kỳ tài chính",
    "finance.settlement.confirm": "Xác nhận chốt sổ",
    "finance.settlement.create": "Lập chốt sổ",
    "finance.settlement.reopen": "Mở lại chốt sổ",
    "finance.settlement.update": "Sửa chốt sổ",
    "finance.settlement.view": "Xem chốt sổ",
    "schedule.manage": "Xếp lịch làm việc",
    "schedule.view.all": "Xem lịch của mọi người",
    "schedule.view.self": "Xem lịch của mình",
    "student.read": "Đọc dữ liệu học sinh",
    "system.diagnostics.view": "Xem chẩn đoán hệ thống",
    "tuition.enrollment.override": "Giảm học phí khi ghi danh",
    "user.reset_password": "Đặt lại mật khẩu",
    "work_registration.period.admin_override": "Sửa đăng ký khi tuần đã đóng",
    "work_registration.self": "Đăng ký ca của mình",
    "work_registration.view.all": "Xem đăng ký của mọi người",
    "working_time.create.self": "Tự chấm công",
    "working_time.lock": "Khóa tháng chấm công",
    "working_time.view.all": "Xem chấm công của mọi người",
    "working_time.view.self": "Xem chấm công của mình",
}

_VERBS = {
    "view": "Xem", "create": "Thêm", "update": "Sửa", "delete": "Xóa", "archive": "Lưu trữ",
    "cancel": "Hủy", "manage": "Quản lý", "import": "Nhập từ file", "export": "Xuất ra file",
    "restore": "Khôi phục",
}


def category_text(category: str) -> str:
    return _CATEGORIES.get(category, category)


def permission_text(name: str) -> str:
    """What a permission lets the user do; an unknown one is named as it is stored."""
    if name in _PERMISSIONS:
        return _PERMISSIONS[name]
    category, _, action = name.rpartition(".")
    if category in _CATEGORIES and action in _VERBS:
        return f"{_VERBS[action]} {_CATEGORIES[category].lower()}"
    return name


MODULES = {
    "student": "Học sinh", "class": "Lớp học", "session": "Buổi học", "attendance": "Điểm danh",
    "enrollment": "Ghi danh", "tuition": "Học phí", "finance": "Tài chính",
    "assessment": "Đánh giá", "attachment": "Tài liệu", "parent": "Phụ huynh",
    "session_note": "Ghi chú buổi học", "student_note": "Ghi chú học sinh",
    "student_highlight": "Điểm nổi bật", "teacher": "Giáo viên",
    "teacher_assignment": "Phân công lớp", "employee": "Nhân viên", "schedule": "Lịch làm việc",
    "work_registration": "Đăng ký ca làm", "working_time": "Chấm công",
    "security": "Bảo mật", "admin": "Quản trị", "system": "Hệ thống",
}
RESULTS = {"success": "Thành công", "failed": "Thất bại"}

_ACTIONS = {
    "ACCEPT": "Duyệt", "ADD_ASSIGNMENT": "Thêm ca làm", "ADD_EXCEPTION": "Thêm ngày khác lịch",
    "ADD_RULE": "Thêm lịch lặp lại", "APPROVE": "Duyệt", "ARCHIVE": "Lưu trữ",
    "ASSIGN": "Phân công", "ASSIGNED": "Phân công", "ATTACH": "Đính kèm",
    "ATTACH_VOUCHER": "Đính kèm chứng từ", "BOOK": "Ghi giờ làm", "CANCEL": "Hủy",
    "CANCELLED": "Hủy", "CHANGE_ROLE": "Đổi vai trò", "CHANGE_STATUS": "Đổi tình trạng",
    "CHECK_IN": "Vào ca", "CHECK_OUT": "Ra ca", "CLOSE_WEEK": "Đóng tuần đăng ký",
    "CONFIGURE_PERIOD": "Đặt kỳ tài chính", "CREATE": "Thêm", "CREATED": "Thêm",
    "CREATE_ROLE": "Thêm vai trò", "CREATE_USER": "Thêm tài khoản",
    "CREATE_WITH_ACCOUNT": "Thêm kèm tài khoản", "CREATE_WITH_EMPLOYEE": "Thêm kèm hồ sơ",
    "CREDIT_ADJUSTMENT": "Điều chỉnh tiền trả trước", "DATA_RESET": "Xóa dữ liệu theo phần",
    "DEACTIVATE_PERIOD": "Ngừng kỳ tài chính", "DELETE": "Xóa", "DELETED": "Xóa",
    "DELETE_ASSIGNMENT": "Xóa ca làm", "DELETE_EMPLOYEE": "Xóa nhân viên",
    "DELETE_EXCEPTION": "Xóa ngày khác lịch", "DELETE_REGISTRATION": "Xóa đăng ký ca",
    "DELETE_ROLE": "Xóa vai trò", "DELETE_RULE": "Xóa lịch lặp lại",
    "DELETE_USER": "Xóa tài khoản", "ENROLL": "Ghi danh",
    "ENROLLMENT_RANGE_MOVED": "Đổi khoảng ghi danh",
    "ENROLLMENT_RECONCILED": "Đối soát ghi danh",
    "ENROLLMENT_RECONCILIATION_REVIEWED_LEGITIMATE": "Xác nhận ghi danh đúng",
    "ENROLLMENT_RESTORED": "Khôi phục ghi danh", "FREEZE": "Bảo lưu",
    "FREEZE_WEEK": "Khóa lịch tuần", "LINK_USER": "Gắn tài khoản",
    "LOCK_MONTH": "Khóa tháng chấm công", "PUBLISH_WEEK": "Công bố lịch tuần",
    "RECONCILE": "Đối soát", "RECONCILED": "Đối soát", "REFUND": "Hoàn tiền", "REMOVE": "Gỡ",
    "REMOVE_VOUCHER": "Gỡ chứng từ", "REOPEN": "Mở lại",
    "REOPEN_REGISTRATION_PERIOD": "Mở lại tuần đăng ký", "REOPEN_WEEK": "Mở lại lịch tuần",
    "RESET_PASSWORD": "Đặt lại mật khẩu", "RESTORE": "Khôi phục", "RESUME": "Học lại",
    "REVIEW_LEGITIMATE": "Xác nhận dữ liệu đúng", "SAVE": "Lưu", "SAVE_SHEET": "Lưu điểm danh",
    "SEED_FROM_REGISTRATION": "Lấy lịch từ đăng ký", "SEED_FROM_TEMPLATE": "Lấy từ lịch lặp lại",
    "SESSION_COMPLETED_WITHOUT_ATTENDANCE": "Hoàn thành buổi chưa điểm danh",
    "SET_ACTIVE": "Bật hoặc tắt", "SET_DEADLINE": "Đặt hạn gửi",
    "SUBMIT_WEEK": "Gửi đăng ký tuần", "TRANSFER": "Chuyển lớp",
    "TUITION_CREDIT_ADJUSTMENT": "Điều chỉnh tiền trả trước",
    "TUITION_ENROLLMENT_DISCOUNT": "Giảm học phí", "TUITION_ENROLLMENT_FREEZE": "Bảo lưu",
    "TUITION_ENROLLMENT_RESUME": "Học lại", "TUITION_ENROLLMENT_TRANSFER": "Chuyển lớp",
    "TUITION_REFUND": "Hoàn học phí", "UNASSIGN": "Gỡ phân công", "UNASSIGNED": "Gỡ phân công",
    "UNLOCK_USER": "Mở khóa tài khoản", "UPDATE": "Sửa", "UPDATED": "Sửa",
    "UPDATE_ROLE": "Sửa vai trò", "UPDATE_RULE": "Sửa lịch lặp lại",
    "UPDATE_USER": "Sửa tài khoản", "UPLOAD": "Tải file lên", "UPLOADED": "Tải file lên",
    "WITHDRAWN": "Cho nghỉ",
}


def action_text(action: str) -> str:
    """What was done; an action without a word here is shown as it is stored."""
    return _ACTIONS.get(action.upper(), action)


__all__ = [
    "MODULES", "RESULTS", "action_text", "category_text", "permission_text", "role_description",
    "role_text", "user_state",
]
