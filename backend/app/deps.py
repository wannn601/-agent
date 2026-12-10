"""鉴权依赖：解析 JWT 并加载当前用户。"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import jwt
from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from .config import settings
from .db import get_db
from .models import User
from .schemas import ApiError

_bearer = HTTPBearer(auto_error=False)


def create_access_token(user_id: int) -> str:
    """签发访问令牌。"""
    expire = datetime.now(timezone.utc) + timedelta(minutes=settings.jwt_expire_minutes)
    payload = {"sub": str(user_id), "exp": expire}
    return jwt.encode(payload, settings.jwt_secret, algorithm=settings.jwt_algorithm)


def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
    db: Session = Depends(get_db),
) -> User:
    """从 Authorization 头解析当前用户，未登录抛 401。"""
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise ApiError("未登录或登录已过期", status_code=401, code=4010)
    try:
        payload = jwt.decode(
            credentials.credentials, settings.jwt_secret, algorithms=[settings.jwt_algorithm]
        )
        user_id = int(payload["sub"])
    except (jwt.PyJWTError, KeyError, ValueError) as exc:
        raise ApiError("未登录或登录已过期", status_code=401, code=4010) from exc
    user = db.get(User, user_id)
    if user is None:
        raise ApiError("用户不存在", status_code=401, code=4011)
    return user
