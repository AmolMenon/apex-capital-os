"""RFC 7807 problem details for the v2 API (application/problem+json).

v1 keeps its existing error bodies; only /api/v2 paths use these handlers.
"""
from __future__ import annotations

from typing import Optional

from fastapi import Request
from fastapi.exception_handlers import (
    http_exception_handler as default_http_handler,
    request_validation_exception_handler as default_validation_handler,
)
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

PROBLEM_BASE = "https://apex-capital.invalid/problems/"
V2_PREFIX = "/api/v2"


class Problem(Exception):
    def __init__(self, status: int, code: str, title: str, detail: Optional[str] = None, headers=None, **extra):
        self.status, self.code, self.title, self.detail = status, code, title, detail
        self.headers, self.extra = headers or {}, extra


def problem_response(request: Request, status: int, code: str, title: str, detail=None, headers=None, **extra):
    body = {"type": PROBLEM_BASE + code.lower().replace("_", "-"), "title": title, "status": status,
            "code": code, "instance": request.url.path}
    if detail:
        body["detail"] = detail
    body.update(extra)
    return JSONResponse(body, status_code=status, media_type="application/problem+json", headers=headers)


async def problem_handler(request: Request, exc: Problem):
    return problem_response(request, exc.status, exc.code, exc.title, exc.detail, exc.headers, **exc.extra)


async def http_exception_handler(request: Request, exc: StarletteHTTPException):
    if not request.url.path.startswith(V2_PREFIX):
        return await default_http_handler(request, exc)
    titles = {401: ("UNAUTHENTICATED", "Authentication required"), 403: ("FORBIDDEN", "Forbidden"),
              404: ("NOT_FOUND", "Not found"), 405: ("METHOD_NOT_ALLOWED", "Method not allowed")}
    code, title = titles.get(exc.status_code, ("HTTP_ERROR", "Request failed"))
    return problem_response(request, exc.status_code, code, title, headers=getattr(exc, "headers", None))


async def validation_exception_handler(request: Request, exc: RequestValidationError):
    if not request.url.path.startswith(V2_PREFIX):
        return await default_validation_handler(request, exc)
    errors = [{"loc": [str(x) for x in e.get("loc", ())], "msg": e.get("msg", "")} for e in exc.errors()]
    return problem_response(request, 422, "VALIDATION_ERROR", "Request validation failed", errors=errors)


def install(app) -> None:
    app.add_exception_handler(Problem, problem_handler)
    app.add_exception_handler(StarletteHTTPException, http_exception_handler)
    app.add_exception_handler(RequestValidationError, validation_exception_handler)
