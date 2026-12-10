"""元数据库连接与会话管理（同步 SQLAlchemy + SQLite）。"""

from __future__ import annotations

from collections.abc import Iterator

from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session, declarative_base, sessionmaker

from .config import settings

engine = create_engine(
    settings.database_url,
    connect_args={"check_same_thread": False},
    future=True,
)


@event.listens_for(engine, "connect")
def _enable_sqlite_foreign_keys(dbapi_connection, _connection_record) -> None:
    """打开外键约束，保证级联删除生效。"""
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.close()


SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)
Base = declarative_base()


def init_db() -> None:
    """启动时自动建表（幂等），并做轻量字段迁移。"""
    from . import models  # noqa: F401  确保模型已注册到 Base.metadata

    settings.ensure_dirs()
    Base.metadata.create_all(bind=engine)
    _migrate_schema()


def _migrate_schema() -> None:
    """旧库补列：agent_runs.config_json（评测追溯用）。"""
    with engine.begin() as connection:
        columns = {
            row[1] for row in connection.exec_driver_sql("PRAGMA table_info(agent_runs)").fetchall()
        }
    if "config_json" in columns:
        return
    with engine.begin() as connection:
        connection.exec_driver_sql(
            "ALTER TABLE agent_runs ADD COLUMN config_json TEXT NOT NULL DEFAULT '{}'"
        )


def get_db() -> Iterator[Session]:
    """FastAPI 依赖：提供请求级数据库会话。"""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
