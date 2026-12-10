"""全局配置：所有可变项均从环境变量读取，禁止硬编码密钥。"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

# backend/ 目录，作为相对路径的基准
BASE_DIR: Path = Path(__file__).resolve().parent.parent
PROJECT_DIR: Path = BASE_DIR.parent

# 先加载项目根目录的 .env，再加载 backend/.env（后者优先）
load_dotenv(PROJECT_DIR / ".env")
load_dotenv(BASE_DIR / ".env")


def _env_str(key: str, default: str) -> str:
    """读取字符串环境变量。"""
    value = os.getenv(key)
    return default if value is None or value == "" else value


def _env_int(key: str, default: int) -> int:
    """读取整型环境变量，非法值回退默认值。"""
    try:
        return int(_env_str(key, str(default)))
    except ValueError:
        return default


def _env_float(key: str, default: float) -> float:
    """读取浮点型环境变量，非法值回退默认值。"""
    try:
        return float(_env_str(key, str(default)))
    except ValueError:
        return default


def _env_bool(key: str, default: bool) -> bool:
    """读取布尔型环境变量。"""
    return _env_str(key, "true" if default else "false").strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }


def _env_path(key: str, default: str) -> Path:
    """读取路径环境变量，相对路径以项目根目录为基准。"""
    raw = Path(_env_str(key, default)).expanduser()
    return raw if raw.is_absolute() else (PROJECT_DIR / raw).resolve()


@dataclass(frozen=True)
class Settings:
    """应用配置集合。"""

    # 鉴权
    jwt_secret: str
    jwt_expire_minutes: int

    # 模型
    llm_base_url: str
    llm_api_key: str
    llm_model: str
    llm_temperature: float
    llm_max_tokens: int
    llm_timeout: float

    # Agent
    max_steps: int
    max_retry_per_tool: int
    tool_timeout: int
    require_confirm: bool
    plan_first: bool
    self_heal: bool

    # 沙箱
    sandbox_mode: str
    sandbox_image: str
    sandbox_memory: str
    sandbox_cpus: str
    sandbox_pids_limit: int

    # 路径
    data_dir: Path
    metadata_db: Path

    # 评测
    judge_model: str

    # 业务常量（不做成环境变量，避免配置面失控）
    jwt_algorithm: str = "HS256"
    max_upload_rows: int = 200_000
    max_sql_rows: int = 50
    sql_scan_limit: int = 5000
    max_output_chars: int = 2000
    confirm_timeout_seconds: int = 600
    eval_case_timeout_seconds: int = 120

    @property
    def uploads_dir(self) -> Path:
        """上传原始文件目录。"""
        return self.data_dir / "uploads"

    @property
    def datasets_dir(self) -> Path:
        """每个数据集一个 SQLite 文件的目录。"""
        return self.data_dir / "datasets"

    @property
    def sandbox_dir(self) -> Path:
        """沙箱临时工作目录。"""
        return self.data_dir / "sandbox"

    @property
    def database_url(self) -> str:
        """元数据库连接串。"""
        return f"sqlite:///{self.metadata_db.as_posix()}"

    def ensure_dirs(self) -> None:
        """创建运行所需目录。"""
        for path in (self.data_dir, self.uploads_dir, self.datasets_dir, self.sandbox_dir):
            path.mkdir(parents=True, exist_ok=True)


settings = Settings(
    jwt_secret=_env_str("JWT_SECRET", "please-change-this-secret"),
    jwt_expire_minutes=_env_int("JWT_EXPIRE_MINUTES", 10080),
    llm_base_url=_env_str("LLM_BASE_URL", "https://api.deepseek.com/v1").rstrip("/"),
    llm_api_key=_env_str("LLM_API_KEY", ""),
    llm_model=_env_str("LLM_MODEL", "deepseek-chat"),
    llm_temperature=_env_float("LLM_TEMPERATURE", 0.1),
    llm_max_tokens=_env_int("LLM_MAX_TOKENS", 1024),
    llm_timeout=_env_float("LLM_TIMEOUT", 60),
    max_steps=_env_int("MAX_STEPS", 10),
    max_retry_per_tool=_env_int("MAX_RETRY_PER_TOOL", 2),
    tool_timeout=_env_int("TOOL_TIMEOUT", 30),
    require_confirm=_env_bool("REQUIRE_CONFIRM", False),
    plan_first=_env_bool("PLAN_FIRST", True),
    self_heal=_env_bool("SELF_HEAL", True),
    sandbox_mode=_env_str("SANDBOX_MODE", "docker").strip().lower(),
    sandbox_image=_env_str("SANDBOX_IMAGE", "data-agent-sandbox:latest"),
    sandbox_memory=_env_str("SANDBOX_MEMORY", "512m"),
    sandbox_cpus=_env_str("SANDBOX_CPUS", "1"),
    sandbox_pids_limit=_env_int("SANDBOX_PIDS_LIMIT", 128),
    data_dir=_env_path("DATA_DIR", "./data"),
    metadata_db=_env_path("METADATA_DB", "./app.db"),
    judge_model=_env_str("JUDGE_MODEL", "deepseek-chat"),
)
