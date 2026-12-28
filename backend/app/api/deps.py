import hmac

from fastapi import Header

from app.core.config import get_settings
from app.core.errors import AppError


class Unauthorized(AppError):
    status_code = 401
    code = "unauthorized"


def require_token(authorization: str | None = Header(default=None)) -> None:
    expected = get_settings().api_token
    if not expected:
        return
    supplied = (authorization or "").removeprefix("Bearer ").strip()
    if not hmac.compare_digest(supplied, expected):
        raise Unauthorized("Missing or invalid API token")
