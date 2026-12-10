"""工具层测试：表名限定、SQL 执行、Python 产物收集与截断。"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from app.agent import tools as tools_module
from app.agent.tools import ToolContext, ToolError, execute_tool, tool_describe_table, tool_run_sql
from app.config import settings


@pytest.fixture()
def tool_context(tmp_path: Path) -> ToolContext:
    """构造带 t_data 的数据集库与原始 CSV。"""
    db_path = tmp_path / "1.db"
    connection = sqlite3.connect(db_path)
    connection.execute("CREATE TABLE t_data (月份 TEXT, 销售额 REAL)")
    connection.executemany(
        "INSERT INTO t_data VALUES (?, ?)",
        [("1月", 120.0), ("2月", 98.0), ("3月", 150.0)],
    )
    connection.commit()
    connection.close()

    source = tmp_path / "sales.csv"
    source.write_text("月份,销售额\n1月,120\n2月,98\n", encoding="utf-8")

    return ToolContext(
        dataset_id=1,
        db_path=str(db_path),
        sandbox_dir=tmp_path / "sandbox",
        run_id=1,
        step_id=1,
        step_index=1,
        source_path=str(source),
        columns=[
            {"name": "月份", "dtype": "TEXT", "sample": ["1月"]},
            {"name": "销售额", "dtype": "REAL", "sample": ["120.0"]},
        ],
    )


def test_describe_table_limited_to_t_data(tool_context: ToolContext) -> None:
    result = tool_describe_table({"table": "t_data"}, tool_context)
    assert "月份" in result.output
    assert "销售额" in result.output
    with pytest.raises(ToolError):
        tool_describe_table({"table": "other_table"}, tool_context)


def test_run_sql_returns_rows_and_real_count(tool_context: ToolContext) -> None:
    result = tool_run_sql({"sql": "SELECT * FROM t_data"}, tool_context)
    payload = json.loads(result.output)
    assert payload["columns"] == ["月份", "销售额"]
    assert payload["row_count"] == 3
    assert len(payload["rows"]) == 3


def test_run_sql_hints_available_columns_on_error(tool_context: ToolContext) -> None:
    with pytest.raises(ToolError) as exc_info:
        tool_run_sql({"sql": "SELECT 不存在的列 FROM t_data"}, tool_context)
    assert "可用列" in str(exc_info.value)
    assert "月份" in str(exc_info.value)


def test_run_sql_rejects_write(tool_context: ToolContext) -> None:
    with pytest.raises(ToolError):
        tool_run_sql({"sql": "DROP TABLE t_data"}, tool_context)


def test_unknown_tool(tool_context: ToolContext) -> None:
    with pytest.raises(ToolError):
        execute_tool("rm_rf", {}, tool_context)


def test_run_python_collects_chart_and_file(
    tool_context: ToolContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(tools_module.shutil, "which", lambda _name: None)
    from app.services import sandbox as sandbox_module

    monkeypatch.setattr(sandbox_module, "docker_available", lambda: False)

    code = """
import pandas as pd
import json
df = pd.read_csv(INPUT_DIR + "/data.csv")
print("行数", len(df))
chart = {
    "title": "月度销售额",
    "option": {
        "xAxis": {"type": "category", "data": df["月份"].tolist()},
        "yAxis": {"type": "value"},
        "series": [{"type": "bar", "data": df["销售额"].tolist()}],
    },
}
with open(OUTPUT_DIR + "/chart_1.json", "w", encoding="utf-8") as handle:
    json.dump(chart, handle, ensure_ascii=False)
with open(OUTPUT_DIR + "/result.csv", "w", encoding="utf-8") as handle:
    handle.write("a,b\\n1,2\\n")
"""
    result = tools_module.tool_run_python({"code": code}, tool_context)
    payload = json.loads(result.output)
    assert payload["exit_code"] == 0
    assert "行数 2" in payload["stdout"]
    types = sorted(artifact.type for artifact in result.artifacts)
    assert types == ["chart", "file"]
    chart = next(item for item in result.artifacts if item.type == "chart")
    assert chart.content["option"]["series"]


def test_run_python_stdout_truncated(
    tool_context: ToolContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.services import sandbox as sandbox_module

    monkeypatch.setattr(sandbox_module, "docker_available", lambda: False)
    result = tools_module.tool_run_python({"code": 'print("x" * 3000)'}, tool_context)
    payload = json.loads(result.output)
    assert len(payload["stdout"]) <= settings.max_output_chars


def test_run_python_blocks_os_import(tool_context: ToolContext) -> None:
    with pytest.raises(ToolError) as exc_info:
        tools_module.tool_run_python({"code": "import os\nprint(os.getcwd())"}, tool_context)
    assert "禁止导入模块 os" in str(exc_info.value)


def test_run_python_blocks_write_outside_output(tool_context: ToolContext) -> None:
    with pytest.raises(ToolError) as exc_info:
        tools_module.tool_run_python(
            {"code": 'open("hack.txt", "w", encoding="utf-8").write("x")'}, tool_context
        )
    assert "OUTPUT_DIR" in str(exc_info.value)
