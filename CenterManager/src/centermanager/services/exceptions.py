# -*- coding: utf-8 -*-
"""
Business exceptions for Service layer.
"""


class StudentServiceError(Exception):
    """Base exception for StudentService."""
    pass


class StudentNotFoundError(StudentServiceError):
    """Raised when a Student is not found (active or including deleted)."""
    pass


class StudentValidationError(StudentServiceError):
    """Raised when validation fails."""
    pass


class StudentAlreadyDeletedError(StudentServiceError):
    """Raised when attempting to delete an already deleted Student."""
    pass


class StudentNotDeletedError(StudentServiceError):
    """Raised when attempting to restore a Student that is not deleted."""
    pass


class ConcurrentModificationError(Exception):
    """Raised when an edit is based on data that somebody has changed since."""

    def __init__(self, message: str = "Dữ liệu đã được người khác thay đổi, vui lòng tải lại."):
        super().__init__(message)
