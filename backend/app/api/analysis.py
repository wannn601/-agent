"""分析运行接口：发起、SSE 流、详情、人工确认、取消。"""

from __future__ import annotations

import json
import queue
import threading
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..agent import events as event_bus
from ..agent.runner import (
    RunOptions,
    get_pending_confirm,
    request_cancel,
    resolve_confirm,
    run_agent,
)
from ..config import settings
from ..db import get_db
from ..deps import get_current_user
from ..models import AgentRun, AgentStep, AnalysisSession, Artifact, User
from ..schemas import AnalysisRunIn, ApiError, ConfirmIn, ok
from ..services import dataset as dataset_service

router = APIRouter(prefix="/analysis", tags=["分析"])

TERMINAL_STATUSES = {"done", "failed", "cancelled"}


def _load_run(db: Session, user: User, run_id: int) -> AgentRun:
    """加载 run 并校验归属。"""
    run = db.get(AgentRun, run_id)
    if run is None:
        raise ApiError("运行不存在", status_code=404, code=4001)
    session = db.get(AnalysisSession, run.session_id)
    if session is None or session.user_id != user.id:
        raise ApiError("运行不存在", status_code=404, code=4001)
    return run


def _step_data(step: AgentStep) -> dict[str, Any]:
    """步骤序列化。"""
    try:
        tool_input = json.loads(step.tool_input_json or "{}")
    except json.JSONDecodeError:
        tool_input = {}
    return {
        "id": step.id,
        "step_index": step.step_index,
        "thought": step.thought,
        "tool_name": step.tool_name,
        "tool_input": tool_input,
        "tool_output": step.tool_output,
        "status": step.status,
        "error": step.error,
        "duration_ms": step.duration_ms,
        "healed": bool(step.healed),
        "created_at": step.created_at,
    }


def _artifact_data(artifact: Artifact) -> dict[str, Any]:
    """产物序列化。"""
    try:
        content = json.loads(artifact.content_json or "{}")
    except json.JSONDecodeError:
        content = {}
    return {
        "id": artifact.id,
        "type": artifact.type,
        "title": artifact.title,
        "content": content,
        "created_at": artifact.created_at,
    }


def _run_config(run: AgentRun) -> dict[str, Any]:
    """解析 run 的配置快照。"""
    try:
        return json.loads(run.config_json or "{}")
    except json.JSONDecodeError:
        return {}


def _run_detail(db: Session, run: AgentRun) -> dict[str, Any]:
    """运行详情（含步骤、产物、计划）。"""
    steps = db.scalars(
        select(AgentStep)
        .where(AgentStep.run_id == run.id)
        .order_by(AgentStep.step_index, AgentStep.id)
    ).all()
    artifacts = db.scalars(
        select(Artifact).where(Artifact.run_id == run.id).order_by(Artifact.id)
    ).all()
    try:
        plan = json.loads(run.plan_json or "[]")
    except json.JSONDecodeError:
        plan = []
    try:
        key_points = json.loads(run.key_points_json or "[]")
    except json.JSONDecodeError:
        key_points = []
    return {
        "id": run.id,
        "session_id": run.session_id,
        "dataset_id": run.dataset_id,
        "question": run.question,
        "status": run.status,
        "plan": plan,
        "answer": run.answer,
        "key_points": key_points,
        "steps": [_step_data(step) for step in steps],
        "artifacts": [_artifact_data(artifact) for artifact in artifacts],
        "step_count": run.step_count,
        "prompt_tokens": run.prompt_tokens,
        "completion_tokens": run.completion_tokens,
        "config": _run_config(run),
        "usage": {
            "prompt_tokens": run.prompt_tokens,
            "completion_tokens": run.completion_tokens,
        },
        "latency_ms": run.latency_ms,
        "error": run.error,
        "created_at": run.created_at,
    }


@router.post("/run")
def start_run(
    payload: AnalysisRunIn,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    """创建分析运行并启动后台线程，立即返回 run_id。"""
    question = payload.question.strip()
    if not question:
        raise ApiError("问题不能为空", status_code=400, code=4002)
    dataset = dataset_service.get_dataset(db, user, payload.dataset_id)

    if payload.session_id is not None:
        session = db.get(AnalysisSession, payload.session_id)
        if (
            session is None
            or session.user_id != user.id
            or session.dataset_id != dataset.id
        ):
            raise ApiError("会话不存在", status_code=404, code=4003)
    else:
        session = AnalysisSession(
            dataset_id=dataset.id,
            user_id=user.id,
            title=question[:20] or "新分析",
        )
        db.add(session)
        db.commit()
        db.refresh(session)

    session.updated_at = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    plan_first = settings.plan_first if payload.plan_first is None else payload.plan_first
    self_heal = settings.self_heal if payload.self_heal is None else payload.self_heal
    require_confirm = (
        settings.require_confirm if payload.require_confirm is None else payload.require_confirm
    )
    run_config = {
        "plan_first": plan_first,
        "self_heal": self_heal,
        "require_confirm": require_confirm,
    }
    run = AgentRun(
        session_id=session.id,
        dataset_id=dataset.id,
        question=question,
        status="pending",
        config_json=json.dumps(run_config, ensure_ascii=False),
    )
    db.add(run)
    db.commit()
    db.refresh(run)

    options = RunOptions(
        plan_first=plan_first,
        self_heal=self_heal,
        require_confirm=require_confirm,
    )
    thread = threading.Thread(
        target=run_agent, args=(run.id, options), name=f"agent-run-{run.id}", daemon=True
    )
    thread.start()
    return ok({"run_id": run.id, "session_id": session.id})


@router.get("/runs/{run_id}")
def get_run(
    run_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    """运行详情，用于刷新后回放。"""
    run = _load_run(db, user, run_id)
    return ok(_run_detail(db, run))


def _collect_replay(db: Session, run: AgentRun) -> tuple[list[tuple[str, dict]], dict[str, Any]]:
    """从数据库重建历史事件，并返回去重状态。"""
    timeline: list[tuple[str, dict]] = [
        ("run_started", {"run_id": run.id, "question": run.question})
    ]
    try:
        plan = json.loads(run.plan_json or "[]")
    except json.JSONDecodeError:
        plan = []
    if plan:
        timeline.append(("plan", {"plan": plan}))

    steps = db.scalars(
        select(AgentStep)
        .where(AgentStep.run_id == run.id)
        .order_by(AgentStep.step_index, AgentStep.id)
    ).all()
    max_step = 0
    result_keys: set[tuple[int, str]] = set()
    for step in steps:
        max_step = max(max_step, step.step_index)
        timeline.append(
            (
                "step",
                {
                    "step_index": step.step_index,
                    "thought": step.thought,
                    "tool_name": step.tool_name,
                    "tool_input": _step_data(step)["tool_input"],
                },
            )
        )
        if step.status in {"error", "skipped"} or step.tool_output:
            result_keys.add((step.step_index, step.tool_name))
            timeline.append(
                (
                    "step_result",
                    {
                        "step_index": step.step_index,
                        "tool_name": step.tool_name,
                        "status": step.status,
                        "output": step.tool_output,
                        "duration_ms": step.duration_ms,
                    },
                )
            )

    artifacts = db.scalars(
        select(Artifact).where(Artifact.run_id == run.id).order_by(Artifact.id)
    ).all()
    artifact_ids: set[int] = set()
    for artifact in artifacts:
        artifact_ids.add(artifact.id)
        data = _artifact_data(artifact)
        timeline.append(
            (
                "artifact",
                {
                    "artifact_id": artifact.id,
                    "type": data["type"],
                    "title": data["title"],
                    "content": data["content"],
                },
            )
        )

    if run.status == "done":
        try:
            key_points = json.loads(run.key_points_json or "[]")
        except json.JSONDecodeError:
            key_points = []
        timeline.append(
            (
                "final",
                {
                    "answer": run.answer or "",
                    "key_points": key_points,
                    "usage": {
                        "prompt_tokens": run.prompt_tokens,
                        "completion_tokens": run.completion_tokens,
                    },
                    "latency_ms": run.latency_ms,
                },
            )
        )
    elif run.status == "failed":
        timeline.append(("error", {"message": run.error or "运行失败"}))
    elif run.status == "cancelled":
        timeline.append(("run_cancelled", {"message": run.error or "运行已取消"}))

    state = {
        "plan_sent": bool(plan),
        "max_step": max_step,
        "result_keys": result_keys,
        "artifact_ids": artifact_ids,
    }
    return timeline, state


def _sse_generator(
    run_id: int, subscriber: queue.Queue, db: Session
) -> Any:
    """先回放数据库历史，再消费实时事件。"""
    try:
        run = db.get(AgentRun, run_id)
        if run is None:
            return
        timeline, state = _collect_replay(db, run)
        for event, data in timeline:
            yield event_bus.sse_format(event, data)
        if run.status == "waiting_confirm":
            pending = get_pending_confirm(run_id)
            if pending is not None:
                yield event_bus.sse_format("awaiting_confirm", pending)
        if run.status in TERMINAL_STATUSES:
            return
        while True:
            try:
                item = subscriber.get(timeout=15)
            except queue.Empty:
                db.expire_all()
                run = db.get(AgentRun, run_id)
                if run is None or run.status in TERMINAL_STATUSES:
                    return
                yield ": ping\n\n"
                continue
            if item["event"] == event_bus.CLOSE_EVENT:
                return
            event = item["event"]
            data = item["data"]
            if event == "run_started":
                continue
            if event == "plan" and state["plan_sent"]:
                continue
            if event == "step" and int(data.get("step_index") or 0) <= state["max_step"]:
                continue
            if event == "step_result":
                key = (int(data.get("step_index") or 0), str(data.get("tool_name") or ""))
                if key in state["result_keys"]:
                    continue
            if event == "artifact" and int(data.get("artifact_id") or 0) in state["artifact_ids"]:
                continue
            yield event_bus.sse_format(event, data)
            if event in {"final", "error", "run_cancelled"}:
                return
    finally:
        event_bus.unsubscribe(run_id, subscriber)


@router.get("/runs/{run_id}/stream")
def stream_run(
    run_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> StreamingResponse:
    """SSE 推送运行事件；支持断线重连后从数据库重放。"""
    _load_run(db, user, run_id)
    subscriber = event_bus.subscribe(run_id)
    return StreamingResponse(
        _sse_generator(run_id, subscriber, db),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.post("/runs/{run_id}/confirm")
def confirm_run(
    run_id: int,
    payload: ConfirmIn,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    """人工确认：继续或跳过，并可选注入反馈。"""
    run = _load_run(db, user, run_id)
    if run.status != "waiting_confirm":
        raise ApiError("该运行当前不需要确认", status_code=400, code=4004)
    if not resolve_confirm(run_id, payload.approve, payload.feedback):
        raise ApiError("确认请求已失效，请刷新后重试", status_code=400, code=4005)
    return ok({"approved": payload.approve})


@router.post("/runs/{run_id}/cancel")
def cancel_run(
    run_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    """取消运行；对已结束的运行返回 cancelled=false。"""
    run = _load_run(db, user, run_id)
    if run.status in TERMINAL_STATUSES:
        return ok({"cancelled": False, "status": run.status})
    request_cancel(run_id)
    return ok({"cancelled": True, "status": run.status})
