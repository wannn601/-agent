"""工具层：5 个工具 + SQL 守卫 + Python 守卫。"""

from __future__ import annotations

import ast
import json
import re
import shutil
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..config import settings
from ..services.dataset import sqlite_uri
from ..services.sandbox import run_python as sandbox_run

# ---------------------------------------------------------------- 守卫


class SqlGuardError(ValueError):
    """SQL 未通过只读校验。"""


class PythonGuardError(ValueError):
    """Python 代码未通过静态校验。"""


class ToolError(Exception):
    """工具执行失败（错误文本会回填给模型）。"""


_ALLOWED_STARTS = {"SELECT", "WITH", "PRAGMA", "EXPLAIN"}
_FORBIDDEN_KEYWORDS = re.compile(
    r"\b(INSERT|UPDATE|DELETE|DROP|ALTER|CREATE|REPLACE|ATTACH|DETACH|VACUUM|REINDEX)\b",
    re.IGNORECASE,
)
_PRAGMA_ALLOWED = re.compile(r"^PRAGMA\s+table_info\s*\(", re.IGNORECASE)
_ALLOWED_MODULES = {"pandas", "numpy", "json", "math", "statistics", "datetime"}
_FORBIDDEN_CALLS = {"eval", "exec", "__import__", "compile"}


def _strip_comments_and_strings(sql: str) -> str:
    """去掉注释与字符串字面量，避免其内部关键字造成误判/绕过。"""
    output: list[str] = []
    index = 0
    length = len(sql)
    while index < length:
        char = sql[index]
        if char == "-" and index + 1 < length and sql[index + 1] == "-":
            while index < length and sql[index] != "\n":
                index += 1
            output.append(" ")
        elif char == "/" and index + 1 < length and sql[index + 1] == "*":
            index += 2
            while index + 1 < length and not (sql[index] == "*" and sql[index + 1] == "/"):
                index += 1
            if index + 1 >= length:
                raise SqlGuardError("SQL 存在未闭合的注释")
            index += 2
            output.append(" ")
        elif char in ("'", '"', "`"):
            quote = char
            index += 1
            closed = False
            while index < length:
                if sql[index] == quote:
                    if index + 1 < length and sql[index + 1] == quote:
                        index += 2
                        continue
                    index += 1
                    closed = True
                    break
                index += 1
            if not closed:
                raise SqlGuardError("SQL 存在未闭合的字符串")
            output.append("''")
        else:
            output.append(char)
            index += 1
    return "".join(output)


def _normalize_sql(sql: str) -> str:
    """校验并返回原始语句体（保留字符串字面量，保证查询语义不变）。"""
    if not isinstance(sql, str) or not sql.strip():
        raise SqlGuardError("SQL 不能为空")
    # 用剥离注释/字符串后的文本做校验，避免字面量里的关键字造成误判或绕过
    cleaned = _strip_comments_and_strings(sql).strip()
    if not cleaned:
        raise SqlGuardError("SQL 不能为空")
    validation_body = cleaned[:-1].rstrip() if cleaned.endswith(";") else cleaned
    if ";" in validation_body:
        raise SqlGuardError("不允许一次执行多条语句")
    matched = re.match(r"^([A-Za-z]+)", validation_body)
    if matched is None:
        raise SqlGuardError("无法识别的 SQL 语句")
    keyword = matched.group(1).upper()
    if keyword not in _ALLOWED_STARTS:
        raise SqlGuardError(
            f"只允许只读查询（SELECT / WITH / PRAGMA table_info / EXPLAIN），收到 {keyword}"
        )
    if keyword == "PRAGMA" and not _PRAGMA_ALLOWED.match(validation_body):
        raise SqlGuardError("只允许 PRAGMA table_info(...)")
    forbidden = _FORBIDDEN_KEYWORDS.search(validation_body)
    if forbidden is not None:
        raise SqlGuardError(f"禁止出现写操作关键字：{forbidden.group(1).upper()}")
    original = sql.strip()
    if original.endswith(";"):
        original = original[:-1].rstrip()
    return original


def sql_guard(sql: str) -> str:
    """只读守卫：校验并对外层加扫描行数限制。"""
    body = _normalize_sql(sql)
    keyword = re.match(r"^([A-Za-z]+)", body).group(1).upper()  # type: ignore[union-attr]
    if keyword in {"PRAGMA", "EXPLAIN"}:
        return body
    if re.search(r"\bLIMIT\b", body, re.IGNORECASE):
        return body
    return f"SELECT * FROM (\n{body}\n) LIMIT {settings.sql_scan_limit}"


def _targets_output_dir(node: ast.AST) -> bool:
    """判断 open 的路径是否指向 OUTPUT_DIR（或 output/ 前缀）。"""
    for child in ast.walk(node):
        if isinstance(child, ast.Name) and child.id == "OUTPUT_DIR":
            return True
        if isinstance(child, ast.Constant) and isinstance(child.value, str):
            normalized = child.value.replace("\\", "/")
            if "output/" in normalized:
                return True
    return False


def python_guard(code: str) -> None:
    """Python 守卫：限制导入模块、危险调用与写文件位置。"""
    if not isinstance(code, str) or not code.strip():
        raise PythonGuardError("代码不能为空")
    try:
        tree = ast.parse(code)
    except SyntaxError as exc:
        raise PythonGuardError(f"代码语法错误：第 {exc.lineno} 行 {exc.msg}") from exc
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                root = alias.name.split(".")[0]
                if root not in _ALLOWED_MODULES:
                    raise PythonGuardError(
                        f"第 {node.lineno} 行禁止导入模块 {root}（仅允许 pandas/numpy/json/math/statistics/datetime）"
                    )
        elif isinstance(node, ast.ImportFrom):
            root = (node.module or "").split(".")[0]
            if root and root not in _ALLOWED_MODULES:
                raise PythonGuardError(
                    f"第 {node.lineno} 行禁止导入模块 {root}（仅允许 pandas/numpy/json/math/statistics/datetime）"
                )
        elif isinstance(node, ast.Call):
            name = None
            if isinstance(node.func, ast.Name):
                name = node.func.id
            elif isinstance(node.func, ast.Attribute):
                name = node.func.attr
            if name in _FORBIDDEN_CALLS:
                raise PythonGuardError(f"第 {node.lineno} 行禁止调用 {name}")
            if name == "open":
                mode_node: ast.AST | None = node.args[1] if len(node.args) > 1 else None
                for keyword in node.keywords:
                    if keyword.arg == "mode":
                        mode_node = keyword.value
                if mode_node is not None:
                    if not (
                        isinstance(mode_node, ast.Constant) and isinstance(mode_node.value, str)
                    ):
                        raise PythonGuardError(f"第 {node.lineno} 行 open 的文件模式必须是字符串常量")
                    if any(flag in mode_node.value for flag in "wax+"):
                        path_node = node.args[0] if node.args else None
                        if path_node is None or not _targets_output_dir(path_node):
                            raise PythonGuardError(
                                f"第 {node.lineno} 行只允许在 OUTPUT_DIR 目录内写文件"
                            )


# ---------------------------------------------------------------- 工具上下文


@dataclass
class ArtifactDraft:
    """待落库产物。"""

    type: str
    title: str
    content: dict[str, Any] = field(default_factory=dict)
    file_path: str | None = None


@dataclass
class ToolContext:
    """工具执行上下文。"""

    dataset_id: int
    db_path: str
    sandbox_dir: Path
    run_id: int
    step_id: int
    step_index: int
    source_path: str
    columns: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class ToolResult:
    """工具结果：回填给模型的文本 + 产物。"""

    output: str
    artifacts: list[ArtifactDraft] = field(default_factory=list)


# ---------------------------------------------------------------- 工具实现


def _readonly_connection(db_path: str) -> sqlite3.Connection:
    """打开只读连接。"""
    connection = sqlite3.connect(sqlite_uri(db_path), uri=True, timeout=5)
    connection.text_factory = lambda raw: raw.decode("utf-8", errors="replace")
    return connection


def tool_list_tables(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
    """列出表名与行数（固定 t_data）。"""
    connection = _readonly_connection(ctx.db_path)
    try:
        row_count = connection.execute("SELECT COUNT(*) FROM t_data").fetchone()[0]
    finally:
        connection.close()
    return ToolResult(output=f"表名：t_data\n行数：{row_count}")


def tool_describe_table(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
    """列名、类型与 3 行样例；只允许 t_data。"""
    table = str(args.get("table") or "").strip()
    if table != "t_data":
        raise ToolError(f"只允许查询表 t_data，收到：{table or '(空)'}")
    connection = _readonly_connection(ctx.db_path)
    try:
        info = connection.execute("PRAGMA table_info(t_data)").fetchall()
        row_count = connection.execute("SELECT COUNT(*) FROM t_data").fetchone()[0]
        samples = connection.execute("SELECT * FROM t_data LIMIT 3").fetchall()
    finally:
        connection.close()
    lines = [f"表 t_data 共 {row_count} 行，列信息："]
    for item in info:
        lines.append(f"- {item[1]} ({item[2] or 'TEXT'})")
    lines.append("样例数据：")
    for row in samples:
        cells = ["NULL" if cell is None else str(cell) for cell in row]
        lines.append("- " + " | ".join(cells))
    return ToolResult(output="\n".join(lines))


def _jsonable(value: Any) -> Any:
    """把 sqlite 返回的单元格转成 JSON 可序列化类型。"""
    if value is None or isinstance(value, (int, float, str, bool)):
        if isinstance(value, float) and value != value:  # NaN
            return None
        return value
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return str(value)


def tool_run_sql(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
    """只读 SQL 查询，最多返回 50 行，row_count 为真实总数。"""
    raw_sql = args.get("sql")
    if not isinstance(raw_sql, str) or not raw_sql.strip():
        raise ToolError("run_sql 需要提供 sql 字符串")
    try:
        body = _normalize_sql(raw_sql)
        guarded = sql_guard(raw_sql)
    except SqlGuardError as exc:
        raise ToolError(f"SQL 被拒绝：{exc}\n提示：只能使用 SELECT/WITH 只读查询，且一次只执行一条语句。") from exc

    columns_hint = "、".join(str(item.get("name")) for item in ctx.columns) or "（未知）"
    connection = _readonly_connection(ctx.db_path)
    try:
        cursor = connection.execute(guarded)
        columns = [description[0] for description in (cursor.description or [])]
        rows = cursor.fetchmany(settings.max_sql_rows)
        keyword = re.match(r"^([A-Za-z]+)", body).group(1).upper()  # type: ignore[union-attr]
        if keyword in {"PRAGMA", "EXPLAIN"}:
            row_count = len(rows)
        else:
            row_count = connection.execute(f"SELECT COUNT(*) FROM (\n{body}\n)").fetchone()[0]
    except sqlite3.Error as exc:
        raise ToolError(
            f"SQL 执行失败：{exc}\n可用列：{columns_hint}\n"
            "请检查列名、表名（t_data）与语法后重试，不要使用不存在的字段。"
        ) from exc
    finally:
        connection.close()

    payload = {
        "columns": columns,
        "rows": [[_jsonable(cell) for cell in row] for row in rows],
        "row_count": int(row_count),
        "truncated": int(row_count) > len(rows),
    }
    return ToolResult(output=json.dumps(payload, ensure_ascii=False))


def _python_error_message(result: Any) -> str:
    """把沙箱报错整理成带行号与异常类型的可操作提示。"""
    stderr = result.stderr or ""
    exception_type = "异常"
    detail = ""
    matched = re.search(r"^(\w+(?:Error|Exception|Interrupt)):\s*(.*)$", stderr, re.MULTILINE)
    if matched:
        exception_type = matched.group(1)
        detail = matched.group(2).strip()
    line_numbers = re.findall(r'line (\d+)', stderr)
    line_hint = ""
    if line_numbers:
        reported = max(1, int(line_numbers[-1]) - result.line_offset)
        line_hint = f"，第 {reported} 行"
    stdout = (result.stdout or "").strip()
    message = f"Python 执行失败（{exception_type}{line_hint}）：{detail or '见下方错误堆栈'}"
    if stdout:
        message += f"\nstdout：{stdout[-500:]}"
    message += f"\n完整错误：\n{stderr[-1200:]}"
    message += "\n提示：请检查列名、变量与输入文件路径（INPUT_DIR），修正后重试。"
    return message


def _collect_artifacts(output_dir: Path) -> tuple[list[ArtifactDraft], list[str]]:
    """收集 output 目录下的图表 JSON 与其他文件。"""
    artifacts: list[ArtifactDraft] = []
    warnings: list[str] = []
    if not output_dir.exists():
        return artifacts, warnings
    for path in sorted(output_dir.rglob("*")):
        if not path.is_file():
            continue
        relative = path.relative_to(output_dir).as_posix()
        if path.name.startswith("chart_") and path.suffix.lower() == ".json":
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                warnings.append(f"{relative} 不是合法 JSON，已跳过")
                continue
            option = data.get("option") if isinstance(data, dict) else None
            if not isinstance(option, dict) or "series" not in option:
                warnings.append(f"{relative} 缺少 option.series，已跳过")
                continue
            title = str(data.get("title") or path.stem)
            artifacts.append(
                ArtifactDraft(type="chart", title=title, content={"title": title, "option": option})
            )
        else:
            artifacts.append(
                ArtifactDraft(
                    type="file",
                    title=path.name,
                    content={"filename": path.name, "size": path.stat().st_size},
                )
            )
    return artifacts, warnings


def tool_run_python(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
    """在沙箱执行 Python 并收集产物。"""
    code = args.get("code")
    if not isinstance(code, str) or not code.strip():
        raise ToolError("run_python 需要提供 code 字符串")
    try:
        python_guard(code)
    except PythonGuardError as exc:
        raise ToolError(f"代码被拒绝：{exc}\n提示：只允许 pandas/numpy/json/math/statistics/datetime，"
                        "仅可在 OUTPUT_DIR 内写文件。") from exc

    step_dir = Path(ctx.sandbox_dir) / str(ctx.run_id) / str(ctx.step_index)
    input_dir = step_dir / "input"
    input_dir.mkdir(parents=True, exist_ok=True)
    source = Path(ctx.source_path)
    target = input_dir / f"data{source.suffix.lower() or '.csv'}"
    if not target.exists():
        shutil.copyfile(source, target)

    result = sandbox_run(code, step_dir, settings.tool_timeout, input_dir)
    artifacts, warnings = _collect_artifacts(step_dir / "output")

    if result.exit_code != 0:
        raise ToolError(_python_error_message(result))

    payload = {
        "stdout": (result.stdout or "")[-settings.max_output_chars :],
        "stderr": (result.stderr or "")[-settings.max_output_chars :],
        "exit_code": result.exit_code,
        "mode": result.mode,
        "files": result.output_files,
        "warnings": warnings,
    }
    return ToolResult(output=json.dumps(payload, ensure_ascii=False), artifacts=artifacts)


def tool_finish(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
    """结束分析并给出结论（由 runner 读取 args 落库）。"""
    answer = args.get("answer")
    if not isinstance(answer, str) or not answer.strip():
        raise ToolError("finish 需要提供 answer（Markdown 字符串）")
    key_points = args.get("key_points") or []
    if not isinstance(key_points, list):
        key_points = [str(key_points)]
    key_points = [str(item).strip() for item in key_points if str(item).strip()][:5]
    if len(key_points) < 2:
        raise ToolError("finish 需要提供 2-5 条 key_points 字符串")
    return ToolResult(
        output=json.dumps({"answer": answer, "key_points": key_points}, ensure_ascii=False)
    )


TOOLS = {
    "list_tables": tool_list_tables,
    "describe_table": tool_describe_table,
    "run_sql": tool_run_sql,
    "run_python": tool_run_python,
    "finish": tool_finish,
}


def execute_tool(name: str, args: dict[str, Any], ctx: ToolContext) -> ToolResult:
    """按名称执行工具，未知工具给出可用列表。"""
    tool = TOOLS.get(name)
    if tool is None:
        raise ToolError(f"未知工具：{name}。可用工具：{', '.join(TOOLS)}")
    if not isinstance(args, dict):
        raise ToolError("action_input 必须是 JSON 对象")
    return tool(args, ctx)
