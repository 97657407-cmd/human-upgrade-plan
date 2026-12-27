"""Application errors shared by the service and HTTP layers."""


class AppError(Exception):
    """An expected error that can be shown to the user."""

    def __init__(self, message, status=400, code="bad_request", details=None):
        super().__init__(message)
        self.message = message
        self.status = status
        self.code = code
        self.details = details


class ValidationError(AppError):
    def __init__(self, message, details=None):
        super().__init__(message, status=422, code="validation_error", details=details)


class NotFoundError(AppError):
    def __init__(self, message="没有找到对应记录"):
        super().__init__(message, status=404, code="not_found")


class ConflictError(AppError):
    def __init__(self, message, code="conflict", details=None):
        super().__init__(message, status=409, code=code, details=details)

