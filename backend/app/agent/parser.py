"""Agent 输出解析：严格 JSON 动作、计划数组，兼容代码块与前后缀文本。"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any


class ParseError(ValueError):
    """模型输出无法解析为合法动作。"""


@dataclass
class AgentAction:
    """一步 ReAct 动作。"""

    thought: str
    action: str
    action_input: dict[str, Any] = field(default_factory=dict)


def _scan_balanced(text: str, open_char: str, close_char: str) -> list[str]:
    """扫描出所有顶层平衡片段（跳过字符串内部）。"""
    results: list[str] = []
    length = len(text)
    index = 0
    while index < length:
        if text[index] != open_char:
            index += 1
            continue
        depth = 0
        in_string = False
        escaped = False
        for cursor in range(index, length):
            char = text[cursor]
            if in_string:
                if escaped:
                    escaped = False
                elif char == "\\":
                    escaped = True
                elif char == '"':
                    in_string = False
                continue
            if char == '"':
                in_string = True
            elif char == open_char:
                depth += 1
            elif char == close_char:
                depth -= 1
                if depth == 0:
                    results.append(text[index : cursor + 1])
                    index = cursor
                    break
        index += 1
    return results


def _parse_candidates(text: str) -> list[str]:
    """生成候选 JSON 文本：代码块内容优先，其次是全文。"""
    candidates: list[str] = []
    for match in re.finditer(r"```(?:json|JSON)?\s*(.*?)```", text, re.S):
        candidates.append(match.group(1).strip())
    candidates.append(text.strip())
    return candidates


def extract_json_object(text: str) -> dict[str, Any]:
    """从模型输出中提取第一个合法 JSON 对象。"""
    if not isinstance(text, str) or not text.strip():
        raise ParseError("模型返回内容为空")
    for candidate in _parse_candidates(text):
        try:
            parsed = json.loads(candidate)
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            pass
        for fragment in _scan_balanced(candidate, "{", "}"):
            try:
                parsed = json.loads(fragment)
            except json.JSONDecodeError:
                continue
            if isinstance(parsed, dict):
                return parsed
    raise ParseError("模型输出不是合法 JSON 对象")


def parse_action_object(obj: dict[str, Any]) -> AgentAction:
    """校验并归一化动作对象。"""
    if not isinstance(obj, dict):
        raise ParseError("动作必须是 JSON 对象")
    action = obj.get("action") or obj.get("tool") or obj.get("tool_name")
    if not isinstance(action, str) or not action.strip():
        raise ParseError("缺少 action 字段（工具名）")
    raw_input = obj.get("action_input", obj.get("tool_input", {}))
    if raw_input is None:
        raw_input = {}
    if isinstance(raw_input, str):
        if not raw_input.strip():
            raw_input = {}
        else:
            try:
                raw_input = json.loads(raw_input)
            except json.JSONDecodeError as exc:
                raise ParseError("action_input 不是合法 JSON 对象") from exc
    if not isinstance(raw_input, dict):
        raise ParseError("action_input 必须是 JSON 对象")
    thought = obj.get("thought") or ""
    if not isinstance(thought, str):
        thought = str(thought)
    return AgentAction(thought=thought.strip(), action=action.strip(), action_input=raw_input)


def parse_agent_output(text: str) -> AgentAction:
    """解析模型一步输出。合法 JSON、带多余文本、字段缺失、非法 JSON 均可区分。"""
    return parse_action_object(extract_json_object(text))


def parse_plan(text: str) -> list[str]:
    """解析规划器输出，失败时返回空计划（不阻塞主流程）。"""
    if not isinstance(text, str) or not text.strip():
        return []
    for candidate in _parse_candidates(text):
        for fragment in _scan_balanced(candidate, "[", "]"):
            try:
                parsed = json.loads(fragment)
            except json.JSONDecodeError:
                continue
            if isinstance(parsed, list):
                return [str(item).strip() for item in parsed if str(item).strip()][:5]
    # 退化：按行解析编号列表
    lines = []
    for raw in text.splitlines():
        line = re.sub(r"^\s*(?:[-*]|\d+[.、)])\s*", "", raw).strip()
        if line and not line.startswith("{") and len(line) <= 120:
            lines.append(line)
    return lines[:5]


def safe_parse_plan(text: str) -> list[str]:
    """带异常保护的计划解析。"""
    try:
        return parse_plan(text)
    except Exception:  # noqa: BLE001 计划失败不影响主流程
        return []
