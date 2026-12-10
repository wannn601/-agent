"""FastAPI 入口：自动建表、统一响应、异常处理、路由注册。"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from .api import analysis, auth, datasets, eval as eval_api, sessions
from .config import settings
from .db import init_db
from .schemas import ApiError

logger = logging.getLogger("data-agent")


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    """启动时建表并准备数据目录。"""
    init_db()
    yield


app = FastAPI(title="数据分析 Agent", version="1.0.0", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.exception_handler(ApiError)
async def handle_api_error(_request: Request, exc: ApiError) -> JSONResponse:
    """业务异常：保留中文提示与业务码。"""
    return JSONResponse(
        status_code=exc.status_code,
        content={"code": exc.code, "message": exc.message, "data": None},
    )


@app.exception_handler(RequestValidationError)
async def handle_validation_error(_request: Request, exc: RequestValidationError) -> JSONResponse:
    """参数校验失败统一返回 400。"""
    errors = exc.errors()
    first = errors[0] if errors else {}
    location = ".".join(str(part) for part in first.get("loc", []))
    reason = first.get("msg", "参数不合法")
    return JSONResponse(
        status_code=400,
        content={"code": 4000, "message": f"请求参数不合法：{location} {reason}", "data": None},
    )


@app.exception_handler(StarletteHTTPException)
async def handle_http_error(_request: Request, exc: StarletteHTTPException) -> JSONResponse:
    """HTTP 异常：如 404 路由不存在。"""
    message = "接口不存在" if exc.status_code == 404 else str(exc.detail)
    return JSONResponse(
        status_code=exc.status_code,
        content={"code": exc.status_code, "message": message, "data": None},
    )


@app.exception_handler(Exception)
async def handle_unexpected_error(_request: Request, exc: Exception) -> JSONResponse:
    """兜底异常：记录日志并返回中文提示。"""
    logger.exception("未处理异常: %s", exc)
    return JSONResponse(
        status_code=500,
        content={"code": 5000, "message": "服务器内部错误，请稍后重试", "data": None},
    )


@app.get("/health")
def health() -> dict[str, str]:
    """健康检查：返回 ok 表示服务与目录、数据库均就绪。"""
    settings.ensure_dirs()
    return {"status": "ok"}


app.include_router(auth.router, prefix="/api/v1")
app.include_router(datasets.router, prefix="/api/v1")
app.include_router(analysis.router, prefix="/api/v1")
app.include_router(sessions.router, prefix="/api/v1")
app.include_router(eval_api.router, prefix="/api/v1")
