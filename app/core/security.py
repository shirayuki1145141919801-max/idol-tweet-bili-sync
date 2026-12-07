import base64
import secrets

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response

from app.core.config import settings
from app.core.logger import redact


def safe_error_message(exc: Exception) -> str:
    return redact(f"{type(exc).__name__}: {exc}")


class AdminAuthMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        if not settings.admin_auth_enabled or request.url.path == "/health":
            return await call_next(request)
        if not settings.admin_password:
            return Response(
                "ADMIN_AUTH_ENABLED=true 时必须设置 ADMIN_PASSWORD",
                status_code=503,
            )
        if self._is_authorized(request.headers.get("authorization", "")):
            return await call_next(request)
        return Response(
            "Authentication required",
            status_code=401,
            headers={"WWW-Authenticate": 'Basic realm="idol-tweet-bili-sync"'},
        )

    def _is_authorized(self, authorization: str) -> bool:
        prefix = "Basic "
        if not authorization.startswith(prefix):
            return False
        try:
            raw = base64.b64decode(authorization[len(prefix) :], validate=True).decode("utf-8")
        except Exception:
            return False
        username, separator, password = raw.partition(":")
        if not separator:
            return False
        return secrets.compare_digest(username, settings.admin_username) and secrets.compare_digest(
            password,
            settings.admin_password,
        )
