"""鉴权接口：注册 / 登录 / 当前用户。"""

from __future__ import annotations

import re

from fastapi import APIRouter, Depends
from passlib.context import CryptContext
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import get_db
from ..deps import create_access_token, get_current_user
from ..models import User
from ..schemas import ApiError, LoginIn, RegisterIn, ok

router = APIRouter(prefix="/auth", tags=["鉴权"])
_pwd = CryptContext(schemes=["bcrypt"], deprecated="auto")
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


@router.post("/register")
def register(payload: RegisterIn, db: Session = Depends(get_db)) -> dict:
    """注册新用户；邮箱格式与唯一性在这里校验。"""
    email = payload.email.strip().lower()
    if not _EMAIL_RE.match(email):
        raise ApiError("邮箱格式不正确", status_code=400, code=1001)
    exists = db.scalar(select(User).where(User.email == email))
    if exists is not None:
        raise ApiError("该邮箱已注册", status_code=400, code=1002)
    user = User(email=email, password_hash=_pwd.hash(payload.password))
    db.add(user)
    db.commit()
    db.refresh(user)
    return ok({"id": user.id, "email": user.email})


@router.post("/login")
def login(payload: LoginIn, db: Session = Depends(get_db)) -> dict:
    """邮箱密码登录，返回 JWT。"""
    email = payload.email.strip().lower()
    user = db.scalar(select(User).where(User.email == email))
    if user is None or not _pwd.verify(payload.password, user.password_hash):
        raise ApiError("邮箱或密码错误", status_code=401, code=1003)
    return ok({"access_token": create_access_token(user.id), "token_type": "bearer"})


@router.get("/me")
def me(user: User = Depends(get_current_user)) -> dict:
    """返回当前登录用户。"""
    return ok({"id": user.id, "email": user.email, "created_at": user.created_at})
