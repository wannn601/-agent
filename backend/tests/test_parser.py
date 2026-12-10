"""Agent 输出解析纯函数测试。"""

from __future__ import annotations

import pytest

from app.agent.parser import (
    ParseError,
    extract_json_object,
    parse_agent_output,
    parse_plan,
    safe_parse_plan,
)


def test_parse_valid_json() -> None:
    text = '{"thought": "先看表结构", "action": "describe_table", "action_input": {"table": "t_data"}}'
    action = parse_agent_output(text)
    assert action.action == "describe_table"
    assert action.action_input == {"table": "t_data"}
    assert action.thought == "先看表结构"


def test_parse_with_prefix_and_suffix() -> None:
    text = '好的，我来分析。\n{"thought": "统计", "action": "run_sql", "action_input": {"sql": "SELECT 1"}}\n以上。'
    action = parse_agent_output(text)
    assert action.action == "run_sql"
    assert action.action_input["sql"] == "SELECT 1"


def test_parse_fenced_code_block() -> None:
    text = '```json\n{"thought": "结束", "action": "finish", "action_input": {"answer": "ok", "key_points": ["a", "b"]}}\n```'
    action = parse_agent_output(text)
    assert action.action == "finish"
    assert action.action_input["key_points"] == ["a", "b"]


def test_parse_string_action_input() -> None:
    text = '{"thought": "x", "action": "run_sql", "action_input": "{\\"sql\\": \\"SELECT 1\\"}"}'
    action = parse_agent_output(text)
    assert action.action_input == {"sql": "SELECT 1"}


def test_parse_missing_action() -> None:
    with pytest.raises(ParseError):
        parse_agent_output('{"thought": "只有思考"}')


def test_parse_invalid_json() -> None:
    with pytest.raises(ParseError):
        extract_json_object("这不是 JSON")
    with pytest.raises(ParseError):
        parse_agent_output('{"action": "run_sql", "action_input": {')


def test_parse_plan_array() -> None:
    plan = parse_plan('```json\n["查看表结构", "按月份统计", "生成图表"]\n```')
    assert plan == ["查看表结构", "按月份统计", "生成图表"]


def test_parse_plan_fallback_and_garbage() -> None:
    assert parse_plan("1. 查看结构\n2. 统计销售额") == ["查看结构", "统计销售额"]
    assert safe_parse_plan("") == []
    assert safe_parse_plan("完全不是数组") == ["完全不是数组"]
