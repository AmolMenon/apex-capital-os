"""
JWT issuing and validation.

Phase 0 changes (SYSTEM_AUDIT S4, S10, S12):
- Uses PyJWT instead of python-jose (unmaintained; open advisories).
- The signing secret comes from validated `settings` only. Previously it was
  read from os.environ with a hard-coded fallback, bypassing the production
  config validator.
- Any malformed, expired or wrong-type token produces a 401, never a 500.
"""
from datetime import datetime, timedelta, timezone
from typing import Optional

import jwt
from fastapi import HTTPException, status
from pydantic import BaseModel

from auth.password import get_password_hash, verify_password  # noqa: F401  (re-exported)
from core.config import settings

REFRESH_TOKEN_EXPIRE_DAYS = 7


class TokenData(BaseModel):
    user_id: str
    role: str


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _encode(data: dict, token_type: str, expires_at: datetime) -> str:
    claims = {**data, "exp": expires_at, "type": token_type}
    return jwt.encode(claims, settings.JWT_SECRET_KEY, algorithm=settings.JWT_ALGORITHM)


def create_access_token(data: dict, expires_delta: Optional[timedelta] = None) -> str:
    expires_at = _now() + (expires_delta or timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES))
    return _encode(data, "access", expires_at)


def create_refresh_token(data: dict) -> str:
    return _encode(data, "refresh", _now() + timedelta(days=REFRESH_TOKEN_EXPIRE_DAYS))


def credentials_exception() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )


def _decode(token: str, expected_type: str) -> TokenData:
    try:
        payload = jwt.decode(token, settings.JWT_SECRET_KEY, algorithms=[settings.JWT_ALGORITHM])
    except jwt.PyJWTError:
        raise credentials_exception()
    user_id = payload.get("sub")
    if payload.get("type") != expected_type or not user_id or not str(user_id).isdigit():
        raise credentials_exception()
    return TokenData(user_id=str(user_id), role=str(payload.get("role") or ""))


def decode_access_token(token: str) -> TokenData:
    return _decode(token, "access")


def decode_refresh_token(token: str) -> TokenData:
    return _decode(token, "refresh")
