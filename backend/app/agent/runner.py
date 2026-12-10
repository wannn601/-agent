"""Agent 主循环：手写 ReAct，上层可选规划器，支持确认、取消与自愈。"""

from __future__ import annotations

import json
import logging
import re
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..config import settings
from ..db import SessionLocal
from ..models import AgentRun, AgentStep, Artifact, Dataset
from ..prompts import SYSTEM_PROMPT, build_dataset_summary, build_plan_messages
from ..services.llm import LLMClient, LLMError, LLMNotConfigured
from . import events
from .parser import AgentAction, ParseError, parse_agent_output, safe_parse_plan
from .tools import ArtifactDraft, ToolContext, ToolError, execute_tool

logger = logging.getLogger("data-agent.runner")


class FatalRunError(Exception):
    """导致运行直接失败的异常。"""


class _Cancelled(Exception):
    """运行被用户取消或确认超时。"""


@dataclass
class RunOptions:
    """单次运行的可调开关（评测会对比这些组合）。"""

    plan_first: bool = True
    self_heal: bool = True
    require_confirm: bool = False
    max_steps: int | None = None


@dataclass
class ConfirmGate:
    """人工确认闸门。"""

    event: threading.Event = field(default_factory=threading.Event)
    approve: bool = False
    feedback: str | None = None

    def resolve(self, approve: bool, feedback: str | None) -> None:
        """提交决定。"""
        self.approve = approve
        self.feedback = feedback
        self.event.set()

    def wait(self, timeout: float) -> bool:
        """阻塞等待，超时返回 False。"""
        return self.event.wait(timeout)


_lock = threading.Lock()
_confirm_gates: dict[int, ConfirmGate] = {}
_cancel_flags: dict[int, threading.Event] = {}
_pending_confirms: dict[int, dict[str, Any]] = {}


def request_cancel(run_id: int) -> None:
    """标记取消，并解除可能存在的确认等待。"""
    with _lock:
        flag = _cancel_flags.setdefault(run_id, threading.Event())
        gate = _confirm_gates.get(run_id)
    flag.set()
    if gate is not None:
        gate.resolve(False, "用户取消运行")


def resolve_confirm(run_id: int, approve: bool, feedback: str | None) -> bool:
    """提交人工确认结果；没有等待中的确认时返回 False。"""
    with _lock:
        gate = _confirm_gates.get(run_id)
    if gate is None:
        return False
    gate.resolve(approve, feedback)
    return True


def get_pending_confirm(run_id: int) -> dict[str, Any] | None:
    """返回等待确认的步骤信息，供 SSE 重连后重新推送。"""
    with _lock:
        info = _pending_confirms.get(run_id)
    return dict(info) if info else None


def _truncate(text: str, limit: int | None = None) -> str:
    """按配置截断长文本。"""
    limit = limit or settings.max_output_chars
    return text if len(text) <= limit else text[:limit] + "……（已截断）"


class AgentRunner:
    """一次 run 的完整执行器；可在后台线程或评测线程中同步调用。"""

    def __init__(self, run_id: int, options: RunOptions | None = None) -> None:
        self.run_id = run_id
        self.options = options or RunOptions()
        self.db = SessionLocal()
        self.run: AgentRun | None = None
        self.dataset: Dataset | None = None
        self.llm = LLMClient()
        self.usage = {"prompt_tokens": 0, "completion_tokens": 0}
        self.plan: list[str] = []
        self.observations: list[dict[str, Any]] = []
        self.extra_messages: list[dict[str, str]] = []
        self.fail_counts: dict[str, int] = {}
        self.failed_steps: list[tuple[int, str]] = []
        self.step_count = 0
        self.started_at = time.perf_counter()
        with _lock:
            self.cancel = _cancel_flags.setdefault(run_id, threading.Event())

    # ------------------------------------------------------------ 生命周期

    def execute(self) -> None:
        """执行入口：所有异常在此收敛为 failed / cancelled。"""
        try:
            self._load()
            self._mark_running()
            if self.options.plan_first:
                self._plan()
            self._react_loop()
        except _Cancelled as exc:
            self._mark_cancelled(str(exc))
        except LLMNotConfigured:
            self._fail("未配置模型服务密钥，请在后端环境变量 LLM_API_KEY 中配置后重试")
        except LLMError as exc:
            self._fail(f"模型调用失败：{exc}")
        except FatalRunError as exc:
            self._fail(str(exc))
        except Exception as exc:  # noqa: BLE001 兜底保证 run 不悬挂
            logger.exception("run %s 执行异常", self.run_id)
            self._fail(f"运行异常：{exc}")
        finally:
            with _lock:
                _confirm_gates.pop(self.run_id, None)
                _cancel_flags.pop(self.run_id, None)
                _pending_confirms.pop(self.run_id, None)
            events.close(self.run_id)
            self.db.close()

    def _load(self) -> None:
        """加载 run 与数据集，不存在则直接失败。"""
        self.run = self.db.get(AgentRun, self.run_id)
        if self.run is None:
            raise FatalRunError(f"运行 {self.run_id} 不存在")
        self.dataset = self.db.get(Dataset, self.run.dataset_id)
        if self.dataset is None:
            raise FatalRunError("数据集不存在")

    def _mark_running(self) -> None:
        """状态置为 running 并推送 run_started。"""
        assert self.run is not None
        self.run.status = "running"
        self.db.commit()
        events.publish(
            self.run_id,
            "run_started",
            {"run_id": self.run_id, "question": self.run.question},
        )

    def _mark_cancelled(self, message: str) -> None:
        """状态置为 cancelled。"""
        if self.run is None:
            return
        self.run.status = "cancelled"
        self.run.error = message
        self._finish_metrics()
        events.publish(self.run_id, "run_cancelled", {"message": message})

    def _fail(self, message: str) -> None:
        """状态置为 failed 并推送 error。"""
        if self.run is None:
            return
        self.run.status = "failed"
        self.run.error = _truncate(message, 2000)
        self._finish_metrics()
        events.publish(self.run_id, "error", {"message": _truncate(message, 2000)})

    def _finish_metrics(self) -> None:
        """写入耗时、token、步数等收尾指标。"""
        assert self.run is not None
        self.run.step_count = self.step_count
        self.run.prompt_tokens = self.usage["prompt_tokens"]
        self.run.completion_tokens = self.usage["completion_tokens"]
        self.run.latency_ms = int((time.perf_counter() - self.started_at) * 1000)
        self.db.commit()

    def _check_cancel(self) -> None:
        """检查取消标记。"""
        if self.cancel.is_set():
            raise _Cancelled("运行已取消")

    # ------------------------------------------------------------ 规划

    def _summary(self) -> str:
        """数据集摘要。"""
        assert self.dataset is not None
        return build_dataset_summary(
            self.dataset.name,
            self.dataset.row_count,
            json.loads(self.dataset.columns_json or "[]"),
        )

    def _call_llm(self, messages: list[dict[str, Any]], max_tokens: int | None = None) -> str:
        """调用模型并累计用量。"""
        result = self.llm.chat(messages, max_tokens=max_tokens)
        self.usage["prompt_tokens"] += result.prompt_tokens
        self.usage["completion_tokens"] += result.completion_tokens
        return result.content

    def _plan(self) -> None:
        """生成 3-5 步参考计划；解析失败退化为空计划。"""
        assert self.run is not None
        messages = build_plan_messages(self.run.question, self._summary())
        content = self._call_llm(messages, max_tokens=400)
        self.plan = safe_parse_plan(content)
        self.run.plan_json = json.dumps(self.plan, ensure_ascii=False)
        self.db.commit()
        events.publish(self.run_id, "plan", {"plan": self.plan})

    # ------------------------------------------------------------ 主循环

    def _react_loop(self) -> None:
        """ReAct 循环：每轮一次模型调用 + 一次工具调用。"""
        max_steps = self.options.max_steps or settings.max_steps
        for step_index in range(1, max_steps + 1):
            self._check_cancel()
            action = self._ask_action(self._build_messages())
            if self._run_step(step_index, action):
                return
        # 达到步数上限，强制模型直接总结
        self._force_finish(max_steps)

    def _ask_action(self, messages: list[dict[str, Any]]) -> AgentAction:
        """要求模型输出动作 JSON；失败时追加纠正消息重试一次。"""
        current = list(messages)
        last_error = ""
        for attempt in range(2):
            self._check_cancel()
            content = self._call_llm(current)
            try:
                return parse_agent_output(content)
            except ParseError as exc:
                last_error = str(exc)
                if attempt == 0:
                    current = current + [
                        {"role": "assistant", "content": content[:1500]},
                        {
                            "role": "user",
                            "content": (
                                "你的输出不是合法 JSON。请只输出一个 JSON 对象，不要代码块或解释，"
                                '格式：{"thought":"...","action":"工具名","action_input":{...}}'
                            ),
                        },
                    ]
        raise FatalRunError(f"模型输出无法解析（已重试一次）：{last_error}")

    def _build_messages(self) -> list[dict[str, Any]]:
        """组装消息：系统提示 + 摘要 + 计划 + 裁剪后的历史。"""
        assert self.run is not None
        system = SYSTEM_PROMPT + "\n\n" + self._summary()
        if self.plan:
            plan_text = "\n".join(f"{index}. {item}" for index, item in enumerate(self.plan, 1))
            system += f"\n\n参考计划（仅供参考，可按实际观察调整）：\n{plan_text}"
        messages: list[dict[str, Any]] = [
            {"role": "system", "content": system},
            {"role": "user", "content": f"用户问题：{self.run.question}"},
        ]
        recent = self.observations[-6:]
        older = self.observations[:-6]
        if older:
            summary_lines = [
                f"- 步骤{item['step_index']} [{item['tool']}]：{item['brief']}" for item in older
            ]
            messages.append(
                {"role": "user", "content": "更早步骤摘要：\n" + "\n".join(summary_lines)}
            )
        for item in recent:
            messages.append(
                {
                    "role": "assistant",
                    "content": json.dumps(
                        {
                            "thought": item["thought"],
                            "action": item["tool"],
                            "action_input": item["input"],
                        },
                        ensure_ascii=False,
                    ),
                }
            )
            messages.append({"role": "user", "content": item["observation"]})
        messages.extend(self.extra_messages)
        return messages

    def _run_step(self, step_index: int, action: AgentAction) -> bool:
        """执行单个工具步骤；返回 True 表示已调用 finish 结束。"""
        self._check_cancel()
        approved, feedback = True, ""
        if self.options.require_confirm:
            approved, feedback = self._wait_confirm(step_index, action)
            if not approved:
                self._save_skipped(step_index, action, feedback)
                return False

        assert self.run is not None
        step = AgentStep(
            run_id=self.run_id,
            step_index=step_index,
            thought=_truncate(action.thought, 1000),
            tool_name=action.action,
            tool_input_json=json.dumps(action.action_input, ensure_ascii=False, default=str),
            status="success",
        )
        self.db.add(step)
        self.db.commit()
        self.db.refresh(step)
        events.publish(
            self.run_id,
            "step",
            {
                "step_index": step_index,
                "thought": action.thought,
                "tool_name": action.action,
                "tool_input": action.action_input,
            },
        )

        ctx = ToolContext(
            dataset_id=self.dataset.id if self.dataset else 0,
            db_path=self.dataset.db_path if self.dataset else "",
            sandbox_dir=Path(settings.sandbox_dir),
            run_id=self.run_id,
            step_id=step.id,
            step_index=step_index,
            source_path=self.dataset.file_path if self.dataset else "",
            columns=json.loads(self.dataset.columns_json or "[]") if self.dataset else [],
        )
        started = time.perf_counter()
        try:
            result = execute_tool(action.action, action.action_input, ctx)
        except ToolError as exc:
            duration = int((time.perf_counter() - started) * 1000)
            self._handle_tool_failure(step, step_index, action, str(exc), duration)
            if not self.options.self_heal:
                raise FatalRunError(f"工具 {action.action} 失败且未开启自愈：{exc}") from exc
            return False
        except Exception as exc:  # noqa: BLE001 工具内部异常统一转为可观测错误
            duration = int((time.perf_counter() - started) * 1000)
            self._handle_tool_failure(step, step_index, action, f"工具执行异常：{exc}", duration)
            if not self.options.self_heal:
                raise FatalRunError(f"工具 {action.action} 异常且未开启自愈：{exc}") from exc
            return False

        duration = int((time.perf_counter() - started) * 1000)
        output = result.output
        step.status = "success"
        step.tool_output = output
        step.duration_ms = duration
        self.db.commit()
        self.step_count = max(self.step_count, step_index)
        self.fail_counts.pop(action.action, None)
        self._mark_healed(action.action)

        if action.action == "finish":
            events.publish(
                self.run_id,
                "step_result",
                {
                    "step_index": step_index,
                    "tool_name": action.action,
                    "status": "success",
                    "output": output,
                    "duration_ms": duration,
                },
            )
            self._finalize(action.action_input, step_index, duration)
            return True

        observation = _truncate(output, 4000)
        self.observations.append(
            {
                "step_index": step_index,
                "thought": action.thought,
                "tool": action.action,
                "input": action.action_input,
                "observation": f"工具 {action.action} 执行成功，结果：\n{observation}",
                "brief": self._brief(output),
            }
        )
        events.publish(
            self.run_id,
            "step_result",
            {
                "step_index": step_index,
                "tool_name": action.action,
                "status": "success",
                "output": output,
                "duration_ms": duration,
            },
        )
        self._save_artifacts(step.id, result.artifacts)
        return False

    def _brief(self, output: str) -> str:
        """把工具结果压成一句话，用于历史摘要。"""
        flat = re.sub(r"\s+", " ", output).strip()
        return flat[:80] + ("……" if len(flat) > 80 else "")

    def _wait_confirm(self, step_index: int, action: AgentAction) -> tuple[bool, str]:
        """等待人工确认；超时视为取消。"""
        assert self.run is not None
        gate = ConfirmGate()
        with _lock:
            _confirm_gates[self.run_id] = gate
            _pending_confirms[self.run_id] = {
                "step_index": step_index,
                "tool_name": action.action,
                "tool_input": action.action_input,
            }
        self.run.status = "waiting_confirm"
        self.db.commit()
        events.publish(
            self.run_id,
            "awaiting_confirm",
            {
                "step_index": step_index,
                "tool_name": action.action,
                "tool_input": action.action_input,
            },
        )
        received = gate.wait(settings.confirm_timeout_seconds)
        with _lock:
            _confirm_gates.pop(self.run_id, None)
            _pending_confirms.pop(self.run_id, None)
        self._check_cancel()
        if not received:
            raise _Cancelled("等待人工确认超时（10 分钟），运行已自动取消")
        self.run.status = "running"
        self.db.commit()
        return gate.approve, gate.feedback or ""

    def _save_skipped(self, step_index: int, action: AgentAction, feedback: str) -> None:
        """记录被用户跳过的步骤，并把反馈作为观察回填。"""
        message = feedback or "用户跳过了该工具"
        step = AgentStep(
            run_id=self.run_id,
            step_index=step_index,
            thought=action.thought,
            tool_name=action.action,
            tool_input_json=json.dumps(action.action_input, ensure_ascii=False, default=str),
            tool_output=_truncate(message),
            status="skipped",
            error=message[:500],
        )
        self.db.add(step)
        self.db.commit()
        self.step_count = max(self.step_count, step_index)
        events.publish(
            self.run_id,
            "step",
            {
                "step_index": step_index,
                "thought": action.thought,
                "tool_name": action.action,
                "tool_input": action.action_input,
            },
        )
        events.publish(
            self.run_id,
            "step_result",
            {
                "step_index": step_index,
                "tool_name": action.action,
                "status": "skipped",
                "output": message,
                "duration_ms": 0,
            },
        )
        self.observations.append(
            {
                "step_index": step_index,
                "thought": action.thought,
                "tool": action.action,
                "input": action.action_input,
                "observation": f"用户跳过了工具 {action.action}。用户反馈：{message}。请调整方案。",
                "brief": f"被跳过：{message[:60]}",
            }
        )

    def _handle_tool_failure(
        self, step: AgentStep, step_index: int, action: AgentAction, message: str, duration: int
    ) -> None:
        """记录失败步骤，必要时注入换路提示。"""
        output = _truncate(message)
        step.status = "error"
        step.tool_output = output
        step.error = message[:1000]
        step.duration_ms = duration
        self.db.commit()
        self.step_count = max(self.step_count, step_index)
        self.failed_steps.append((step.id, action.action))
        count = self.fail_counts.get(action.action, 0) + 1
        self.fail_counts[action.action] = count
        events.publish(
            self.run_id,
            "step_result",
            {
                "step_index": step_index,
                "tool_name": action.action,
                "status": "error",
                "output": output,
                "duration_ms": duration,
            },
        )
        self.observations.append(
            {
                "step_index": step_index,
                "thought": action.thought,
                "tool": action.action,
                "input": action.action_input,
                "observation": f"工具 {action.action} 执行失败：\n{output}",
                "brief": f"失败：{self._brief(message)}",
            }
        )
        if count >= settings.max_retry_per_tool:
            self.extra_messages.append(
                {
                    "role": "user",
                    "content": (
                        f"注意：工具 {action.action} 已连续失败 {count} 次，"
                        "请换一种方式（换工具或修正参数）或调用 finish 说明原因。"
                    ),
                }
            )

    def _mark_healed(self, tool_name: str) -> None:
        """同一工具后续成功后，把之前的失败步骤标记为已自愈。"""
        remaining: list[tuple[int, str]] = []
        for step_id, failed_tool in self.failed_steps:
            if failed_tool == tool_name:
                step = self.db.get(AgentStep, step_id)
                if step is not None:
                    step.healed = 1
                    self.db.commit()
            else:
                remaining.append((step_id, failed_tool))
        self.failed_steps = remaining

    def _save_artifacts(self, step_id: int, drafts: list[ArtifactDraft]) -> None:
        """把工具产出的图表/文件落库并推送。"""
        for draft in drafts:
            artifact = Artifact(
                run_id=self.run_id,
                step_id=step_id,
                type=draft.type,
                title=draft.title,
                content_json=json.dumps(draft.content, ensure_ascii=False, default=str),
                file_path=draft.file_path,
            )
            self.db.add(artifact)
            self.db.commit()
            self.db.refresh(artifact)
            events.publish(
                self.run_id,
                "artifact",
                {
                    "artifact_id": artifact.id,
                    "type": artifact.type,
                    "title": artifact.title,
                    "content": draft.content,
                },
            )

    def _finalize(self, action_input: dict[str, Any], step_index: int, duration: int) -> None:
        """写入最终结论并推送 final。"""
        assert self.run is not None
        answer = str(action_input.get("answer") or "")
        key_points = action_input.get("key_points") or []
        if not isinstance(key_points, list):
            key_points = [str(key_points)]
        key_points = [str(item) for item in key_points if str(item).strip()][:5]
        self.run.answer = answer
        self.run.key_points_json = json.dumps(key_points, ensure_ascii=False)
        self.run.status = "done"
        self.step_count = max(self.step_count, step_index)
        self._finish_metrics()
        events.publish(
            self.run_id,
            "final",
            {
                "answer": answer,
                "key_points": key_points,
                "usage": dict(self.usage),
                "latency_ms": int((time.perf_counter() - self.started_at) * 1000),
            },
        )

    def _force_finish(self, max_steps: int) -> None:
        """达到步数上限，强制要求模型总结。"""
        self.extra_messages.append(
            {
                "role": "user",
                "content": "已达到最大步数限制，请立即调用 finish 给出当前可得到的结论，并说明未完成的部分。",
            }
        )
        action = self._ask_action(self._build_messages())
        if action.action != "finish":
            raise FatalRunError(f"已达到最大步数（{max_steps}）且未调用 finish")
        self._run_step(max_steps + 1, action)


def run_agent(run_id: int, options: RunOptions | None = None) -> None:
    """同步执行一次 run（供后台线程与评测复用）。"""
    AgentRunner(run_id, options).execute()
