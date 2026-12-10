"""请求/响应模型与统一响应格式。"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class ApiError(Exception):
    """业务异常：HTTP 状态码 + 中文提示 + 业务错误码。"""

    def __init__(self, message: str, status_code: int = 400, code: int = 1000) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.code = code


def ok(data: Any = None) -> dict[str, Any]:
    """统一成功响应。"""
    return {"code": 0, "message": "ok", "data": data}


class RegisterIn(BaseModel):
    """注册请求。"""

    email: str = Field(min_length=3, max_length=200)
    password: str = Field(min_length=6, max_length=128)


class LoginIn(BaseModel):
    """登录请求。"""

    email: str = Field(min_length=3, max_length=200)
    password: str = Field(min_length=1, max_length=128)


class AnalysisRunIn(BaseModel):
    """发起分析请求。"""

    dataset_id: int
    session_id: int | None = None
    question: str = Field(min_length=1, max_length=2000)
    require_confirm: bool | None = None
    plan_first: bool | None = None
    self_heal: bool | None = None


class ConfirmIn(BaseModel):
    """人工确认请求。"""

    approve: bool
    feedback: str | None = None


class EvalRunIn(BaseModel):
    """启动评测请求。"""

    dataset_id: int
    configs: list[dict[str, bool]] | None = None
