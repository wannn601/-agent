"""中文提示词：系统提示词、数据摘要、规划指令。"""

from __future__ import annotations

from typing import Any

SYSTEM_PROMPT = """你是数据分析助手，通过调用工具完成用户的分析需求。

工作方式：
1. 先了解数据结构，再动手分析；不确定字段含义时先看样例数据。
2. 每次只调用一个工具，观察结果后再决定下一步。
3. 分析完成后必须调用 finish 给出结论。
4. 只能使用只读查询，禁止任何写操作。

输出格式（必须是严格 JSON，不要输出多余文本）：
{"thought": "你的思考", "action": "工具名", "action_input": {...}}

可用工具：
- list_tables: {}
- describe_table: {"table": "t_data"}
- run_sql: {"sql": "SELECT ..."}
- run_python: {"code": "import pandas as pd ..."}
- finish: {"answer": "Markdown 结论", "key_points": ["要点1", "要点2"]}

图表要求：在 run_python 中把 ECharts 配置写入 OUTPUT_DIR + "/chart_1.json"，
格式为：
{"title": "月度销售趋势", "option": {"xAxis": {"type": "category", "data": ["1月", "2月"]}, "yAxis": {"type": "value"}, "series": [{"type": "line", "data": [120, 98]}]}}

代码运行环境约定：
- 数据集文件位于 INPUT_DIR：CSV 为 data.csv，Excel 为 data.xlsx；
- 图表配置必须写入 OUTPUT_DIR 目录下的 chart_1.json、chart_2.json；
- 只允许导入 pandas、numpy、json、math、statistics、datetime，禁止导入 os、sys、subprocess 等模块；
- 只有当无法用 run_sql 完成时才使用 run_python。

规则：
- 所有数字必须来自工具结果，禁止编造。
- 结论必须包含具体数值和对比（如“下降 23%”）。
- 用简体中文回答。"""


def build_dataset_summary(
    name: str,
    row_count: int,
    columns: list[dict[str, Any]],
    max_chars: int = 1000,
) -> str:
    """构造数据集摘要，控制在 max_chars 字符内。"""
    lines = [f"数据集：{name}", f"表名：t_data，共 {row_count} 行", "列信息："]
    for column in columns:
        samples = "、".join(str(item) for item in column.get("sample", [])[:2]) or "无"
        line = f"- {column.get('name')} ({column.get('dtype', 'TEXT')})，样例：{samples}"
        if sum(len(item) + 1 for item in lines) + len(line) > max_chars:
            lines.append("- ……（列信息已省略）")
            break
        lines.append(line)
    return "\n".join(lines)


def build_plan_messages(question: str, summary: str) -> list[dict[str, str]]:
    """规划器消息：只输出 JSON 数组。"""
    return [
        {
            "role": "system",
            "content": (
                "你是数据分析规划师。根据用户问题和数据结构，给出 3-5 条中文分析步骤。"
                "只输出 JSON 数组，不要解释，例如：[\"查看表结构\", \"按月份统计销售额\"]。"
            ),
        },
        {"role": "user", "content": f"{summary}\n\n用户问题：{question}"},
    ]
