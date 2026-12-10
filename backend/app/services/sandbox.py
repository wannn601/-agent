"""Python 执行沙箱：Docker 优先，Docker 不可用时自动降级为子进程。"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
import uuid
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from ..config import settings

# 单行 preamble 之外的说明：用多行但记录行数，便于把报错行号换算回用户代码
PREAMBLE = """import sys as _sys
try:
    _sys.stdout.reconfigure(encoding="utf-8")
    _sys.stderr.reconfigure(encoding="utf-8")
except Exception:
    pass
INPUT_DIR = {input_dir!r}
OUTPUT_DIR = {output_dir!r}
"""
PREAMBLE_LINES = PREAMBLE.count("\n")


@dataclass
class SandboxResult:
    """沙箱执行结果。"""

    stdout: str
    stderr: str
    exit_code: int
    duration_ms: int
    output_files: list[str] = field(default_factory=list)
    mode: str = "subprocess"
    line_offset: int = PREAMBLE_LINES


@lru_cache(maxsize=1)
def docker_available() -> bool:
    """检测 Docker 是否可用（结果缓存）。"""
    if shutil.which("docker") is None:
        return False
    try:
        probe = subprocess.run(
            ["docker", "info"], capture_output=True, timeout=10, check=False
        )
        return probe.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def _collect_output_files(output_dir: Path) -> list[str]:
    """收集 output 目录下的文件名（相对路径）。"""
    if not output_dir.exists():
        return []
    return sorted(
        path.relative_to(output_dir).as_posix()
        for path in output_dir.rglob("*")
        if path.is_file()
    )


def _docker_command(
    input_dir: Path, output_dir: Path, script_path: Path, container_name: str
) -> list[str]:
    """按规格拼装 docker run 命令。"""
    return [
        "docker",
        "run",
        "--rm",
        "--name",
        container_name,
        "--network",
        "none",
        "--memory",
        settings.sandbox_memory,
        "--cpus",
        settings.sandbox_cpus,
        "--pids-limit",
        str(settings.sandbox_pids_limit),
        "-v",
        f"{input_dir}:/data/input:ro",
        "-v",
        f"{output_dir}:/data/output",
        "-v",
        f"{script_path}:/data/script.py:ro",
        settings.sandbox_image,
        "python",
        "/data/script.py",
    ]


def _run_once(
    command: list[str], cwd: Path | None, timeout: int, env: dict[str, str] | None
) -> tuple[subprocess.CompletedProcess[str] | None, int, str]:
    """执行命令，返回 (结果, 耗时, 额外错误)。"""
    started = time.perf_counter()
    try:
        completed = subprocess.run(
            command,
            cwd=cwd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            env=env,
            check=False,
        )
        return completed, int((time.perf_counter() - started) * 1000), ""
    except subprocess.TimeoutExpired:
        return None, int((time.perf_counter() - started) * 1000), f"执行超时（{timeout} 秒），已终止"
    except OSError as exc:
        return None, int((time.perf_counter() - started) * 1000), f"沙箱启动失败：{exc}"


def _kill_docker_container(container_name: str) -> None:
    """超时后强制移除容器。"""
    try:
        subprocess.run(
            ["docker", "rm", "-f", container_name],
            capture_output=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        pass


def run_python(
    code: str,
    session_dir: Path,
    timeout: int,
    input_dir: Path | None = None,
) -> SandboxResult:
    """在沙箱中执行代码；Docker 不可用时自动降级。"""
    session_dir = Path(session_dir).resolve()
    session_dir.mkdir(parents=True, exist_ok=True)
    output_dir = session_dir / "output"
    output_dir.mkdir(parents=True, exist_ok=True)
    input_dir = Path(input_dir).resolve() if input_dir else (session_dir / "input")
    input_dir.mkdir(parents=True, exist_ok=True)

    use_docker = settings.sandbox_mode == "docker" and docker_available()
    if use_docker:
        script = session_dir / "script.py"
        script.write_text(
            PREAMBLE.format(input_dir="/data/input", output_dir="/data/output") + code,
            encoding="utf-8",
        )
        container_name = f"data-agent-sbx-{uuid.uuid4().hex[:12]}"
        completed, duration_ms, extra_error = _run_once(
            _docker_command(input_dir, output_dir, script, container_name),
            cwd=None,
            timeout=timeout,
            env=None,
        )
        if completed is None:
            _kill_docker_container(container_name)
        if completed is not None and completed.returncode == 125:
            # 125 表示 Docker 自身失败（守护进程/镜像问题），降级重跑
            use_docker = False
        else:
            return SandboxResult(
                stdout=(completed.stdout if completed else ""),
                stderr=(completed.stderr if completed else "") + (extra_error or ""),
                exit_code=(completed.returncode if completed else -1),
                duration_ms=duration_ms,
                output_files=_collect_output_files(output_dir),
                mode="docker",
            )

    script = session_dir / "script.py"
    script.write_text(
        PREAMBLE.format(input_dir=str(input_dir), output_dir=str(output_dir)) + code,
        encoding="utf-8",
    )
    env = {
        "PATH": os.environ.get("PATH", ""),
        "PYTHONIOENCODING": "utf-8",
        "PYTHONUNBUFFERED": "1",
    }
    if os.name == "nt":
        # Windows 下缺少 SYSTEMROOT 会导致解释器启动异常，仅为兼容本地演示
        env["SYSTEMROOT"] = os.environ.get("SYSTEMROOT", "")
    completed, duration_ms, extra_error = _run_once(
        [sys.executable, "-I", str(script)],
        cwd=session_dir,
        timeout=timeout,
        env=env,
    )
    return SandboxResult(
        stdout=(completed.stdout if completed else ""),
        stderr=(completed.stderr if completed else "") + (extra_error or ""),
        exit_code=(completed.returncode if completed else -1),
        duration_ms=duration_ms,
        output_files=_collect_output_files(output_dir),
        mode="subprocess",
    )
