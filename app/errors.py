"""领域错误：统一映射为 HTTP 状态码与稳定错误码。"""
from __future__ import annotations


class AppError(Exception):
    """所有可预期业务错误的基类。"""

    status_code = 500
    code = "internal_error"

    def __init__(self, message: str, *, status_code: int | None = None, code: str | None = None) -> None:
        super().__init__(message)
        self.message = message
        if status_code is not None:
            self.status_code = status_code
        if code is not None:
            self.code = code


class NotFoundError(AppError):
    status_code = 404
    code = "tag_not_found"


class VersionNotFoundError(AppError):
    status_code = 404
    code = "version_not_found"


class AuthRequiredError(AppError):
    """没有携带 Authorization 头或头为空。"""

    status_code = 401
    code = "auth_required"


class TokenInvalidError(AppError):
    """令牌格式、算法、签名、claims 不合法。"""

    status_code = 401
    code = "token_invalid"


class TokenExpiredError(AppError):
    """令牌 exp 已过期。"""

    status_code = 401
    code = "token_expired"


class VersionConflictError(AppError):
    status_code = 409
    code = "version_conflict"


class NameConflictError(AppError):
    status_code = 409
    code = "name_conflict"


class HasChildrenError(AppError):
    status_code = 409
    code = "has_children"


class InvalidVersionError(AppError):
    status_code = 422
    code = "invalid_version"


class InvalidParentError(AppError):
    status_code = 422
    code = "invalid_parent"


class InvalidFieldError(AppError):
    status_code = 422
    code = "invalid_field"
