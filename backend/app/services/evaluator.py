"""评测系统：4 组配置串行执行、核心指标汇总、Markdown 报表导出。"""

from __future__ import annotations

import json
import logging
import math
import threading
import time
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select

from ..agent.runner import RunOptions, request_cancel, run_agent
from ..config import settings
from ..db import SessionLocal
from ..models import AgentRun, AgentStep, AnalysisSession, Artifact, Dataset, EvalCase, EvalResult, EvalRun

logger = logging.getLogger("data-agent.evaluator")

DEFAULT_CONFIGS: list[dict[str, bool]] = [
    {"plan_first": True, "self_heal": True},
    {"plan_first": True, "self_heal": False},
    {"plan_first": False, "self_heal": True},
    {"plan_first": False, "self_heal": False},
]


def _config_label(config: dict[str, bool]) -> str:
    """配置的中文名称。"""
    plan = "先规划" if config.get("plan_first") else "直接执行"
    heal = "自愈开" if config.get("self_heal") else "自愈关"
    return f"{plan} / {heal}"


def keyword_hit_rate(answer: str | None, expected_keywords: str) -> float:
    """关键词命中率：命中的关键词数 / 关键词总数。"""
    keywords = [item.strip() for item in (expected_keywords or "").split("|") if item.strip()]
    if not keywords:
        return 1.0
    text = (answer or "").lower()
    hit = sum(1 for keyword in keywords if keyword.lower() in text)
    return hit / len(keywords)


def _percentile(values: list[int], ratio: float) -> int:
    """简单百分位（最近秩法）。"""
    if not values:
        return 0
    ordered = sorted(values)
    index = max(0, min(len(ordered) - 1, math.ceil(ratio * len(ordered)) - 1))
    return ordered[index]


def _new_session(db, dataset: Dataset, eval_run_id: int) -> int:
    """为评测创建独立会话（run 需要 session 外键）。"""
    session = AnalysisSession(
        dataset_id=dataset.id,
        user_id=dataset.user_id,
        title=f"评测 #{eval_run_id}",
    )
    db.add(session)
    db.commit()
    db.refresh(session)
    return session.id


def _execute_case(
    dataset: Dataset, case: EvalCase, config: dict[str, bool], session_id: int
) -> dict[str, Any]:
    """同步执行一条用例，超时视为失败。"""
    db = SessionLocal()
    try:
        run = AgentRun(
            session_id=session_id,
            dataset_id=dataset.id,
            question=case.question,
            status="pending",
        )
        db.add(run)
        db.commit()
        db.refresh(run)
        run_id = run.id
    finally:
        db.close()

    started = time.perf_counter()
    worker = threading.Thread(
        target=run_agent,
        args=(run_id, RunOptions(plan_first=config.get("plan_first", True), self_heal=config.get("self_heal", True), require_confirm=False)),
        name=f"eval-run-{run_id}",
        daemon=True,
    )
    worker.start()
    worker.join(settings.eval_case_timeout_seconds)
    timed_out = worker.is_alive()
    if timed_out:
        request_cancel(run_id)
        worker.join(10)

    db = SessionLocal()
    try:
        run = db.get(AgentRun, run_id, populate_existing=True)
        assert run is not None
        steps = db.scalars(select(AgentStep).where(AgentStep.run_id == run_id)).all()
        artifacts = db.scalars(select(Artifact).where(Artifact.run_id == run_id)).all()
        sql_error = any(step.tool_name == "run_sql" and step.status == "error" for step in steps)
        healed = any(step.healed for step in steps)
        has_error = any(step.status == "error" for step in steps)
        has_chart = any(artifact.type == "chart" for artifact in artifacts)
        hit_rate = keyword_hit_rate(run.answer, case.expected_keywords)
        chart_ok = (not case.expected_chart) or has_chart
        success = run.status == "done" and hit_rate >= 0.6 and chart_ok
        if timed_out:
            reason = f"超时（{settings.eval_case_timeout_seconds} 秒）"
        elif run.status != "done":
            reason = f"运行状态 {run.status}：{run.error or '未知原因'}"
        elif hit_rate < 0.6:
            reason = f"关键词命中率 {hit_rate:.0%} 低于 60%"
        elif not chart_ok:
            reason = "未产出期望的图表"
        else:
            reason = ""
        return {
            "run_id": run_id,
            "success": success,
            "steps": run.step_count,
            "sql_error": sql_error,
            "healed": healed,
            "has_error": has_error,
            "has_chart": has_chart,
            "latency_ms": run.latency_ms or int((time.perf_counter() - started) * 1000),
            "tokens": run.prompt_tokens + run.completion_tokens,
            "hit_rate": round(hit_rate, 4),
            "answer": run.answer or "",
            "status": run.status,
            "failure_reason": reason,
        }
    finally:
        db.close()


def _summarize(results: list[dict[str, Any]]) -> dict[str, Any]:
    """按指标定义汇总一组配置的结果。"""
    total = len(results)
    if total == 0:
        return {
            "success_rate": 0.0,
            "avg_steps": 0.0,
            "sql_error_rate": 0.0,
            "heal_rate": 0.0,
            "chart_rate": 0.0,
            "avg_latency_ms": 0,
            "p95_latency_ms": 0,
            "avg_tokens": 0,
        }
    successes = [item for item in results if item["success"]]
    error_runs = [item for item in results if item["has_error"]]
    healed_runs = [item for item in error_runs if item["success"]]
    latencies = [int(item["latency_ms"]) for item in results]
    return {
        "success_rate": round(len(successes) / total, 4),
        "avg_steps": round(
            sum(item["steps"] for item in successes) / len(successes), 2
        )
        if successes
        else 0.0,
        "sql_error_rate": round(
            sum(1 for item in results if item["sql_error"]) / total, 4
        ),
        "heal_rate": round(len(healed_runs) / len(error_runs), 4) if error_runs else 0.0,
        "chart_rate": round(sum(1 for item in results if item["has_chart"]) / total, 4),
        "avg_latency_ms": int(sum(latencies) / total),
        "p95_latency_ms": _percentile(latencies, 0.95),
        "avg_tokens": int(sum(int(item["tokens"]) for item in results) / total),
    }


def run_evaluation(eval_run_id: int) -> None:
    """评测入口：串行执行所有用例 × 所有配置，实时写进度。"""
    db = SessionLocal()
    try:
        eval_run = db.get(EvalRun, eval_run_id)
        if eval_run is None:
            return
        dataset = db.get(Dataset, eval_run.dataset_id)
        if dataset is None:
            eval_run.status = "failed"
            eval_run.metrics_json = json.dumps({"error": "数据集不存在"}, ensure_ascii=False)
            db.commit()
            return
        configs = json.loads(eval_run.config_json)
        cases = db.scalars(
            select(EvalCase).where(EvalCase.dataset_id == dataset.id).order_by(EvalCase.id)
        ).all()
        total = len(cases) * len(configs)
        session_id = _new_session(db, dataset, eval_run_id)

        summaries: list[dict[str, Any]] = [
            {"index": index, "config": config, "label": _config_label(config), "metrics": {}}
            for index, config in enumerate(configs)
        ]
        done = 0
        stored: list[dict[str, Any]] = []
        for index, config in enumerate(configs):
            config_results: list[dict[str, Any]] = []
            for case in cases:
                outcome = _execute_case(dataset, case, config, session_id)
                config_results.append(outcome)
                stored.append({"index": index, "case": case, "outcome": outcome})
                result_row = EvalResult(
                    eval_run_id=eval_run_id,
                    case_id=case.id,
                    agent_run_id=outcome["run_id"],
                    success=1 if outcome["success"] else 0,
                    steps=outcome["steps"],
                    sql_error=1 if outcome["sql_error"] else 0,
                    healed=1 if outcome["healed"] else 0,
                    latency_ms=outcome["latency_ms"],
                    tokens=outcome["tokens"],
                    detail_json=json.dumps(
                        {
                            "config_index": index,
                            "config": config,
                            "question": case.question,
                            "expected_keywords": case.expected_keywords,
                            "expected_chart": case.expected_chart,
                            "difficulty": case.difficulty,
                            "hit_rate": outcome["hit_rate"],
                            "has_chart": outcome["has_chart"],
                            "answer": outcome["answer"][:500],
                            "failure_reason": outcome["failure_reason"],
                        },
                        ensure_ascii=False,
                    ),
                )
                db.add(result_row)
                done += 1
                metrics_progress = {
                    "progress": {"done": done, "total": total},
                    "configs": summaries,
                }
                eval_run.metrics_json = json.dumps(metrics_progress, ensure_ascii=False)
                db.commit()
            summaries[index]["metrics"] = _summarize(config_results)
            eval_run.metrics_json = json.dumps(
                {"progress": {"done": done, "total": total}, "configs": summaries},
                ensure_ascii=False,
            )
            db.commit()

        eval_run.status = "done"
        eval_run.metrics_json = json.dumps(
            {"progress": {"done": done, "total": total}, "configs": summaries},
            ensure_ascii=False,
        )
        db.commit()
    except Exception as exc:  # noqa: BLE001 评测失败要落库而不是悬挂
        logger.exception("评测执行失败")
        db.rollback()
        eval_run = db.get(EvalRun, eval_run_id)
        if eval_run is not None:
            eval_run.status = "failed"
            eval_run.metrics_json = json.dumps(
                {"error": f"评测执行失败：{exc}"}, ensure_ascii=False
            )
            db.commit()
    finally:
        db.close()


def export_markdown(db, eval_run: EvalRun) -> str:
    """生成 Markdown 评测报表：配置对比 + 失败用例明细。"""
    dataset = db.get(Dataset, eval_run.dataset_id)
    metrics = json.loads(eval_run.metrics_json or "{}")
    configs = metrics.get("configs") or []
    results = db.scalars(
        select(EvalResult).where(EvalResult.eval_run_id == eval_run.id).order_by(EvalResult.id)
    ).all()
    detail_by_config: dict[int, list[dict[str, Any]]] = {}
    for row in results:
        detail = json.loads(row.detail_json or "{}")
        detail_by_config.setdefault(int(detail.get("config_index", 0)), []).append(detail)

    lines = [
        "# 数据分析 Agent 评测报告",
        "",
        f"- 数据集：{dataset.name if dataset else '未知'}",
        f"- 评测编号：{eval_run.id}",
        f"- 生成时间：{datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S')}（UTC）",
        f"- 用例数：{len({row.case_id for row in results})}",
        "",
        "## 一、配置对比",
        "",
        "| 配置 | 成功率 | 平均步数 | SQL 报错率 | 自愈率 | 图表率 | 平均耗时(ms) | P95 耗时(ms) | 平均 tokens |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for item in configs:
        m = item.get("metrics") or {}
        lines.append(
            "| {label} | {success_rate:.1%} | {avg_steps} | {sql_error_rate:.1%} | "
            "{heal_rate:.1%} | {chart_rate:.1%} | {avg_latency_ms} | {p95_latency_ms} | {avg_tokens} |".format(
                label=item.get("label", ""),
                success_rate=float(m.get("success_rate", 0)),
                avg_steps=m.get("avg_steps", 0),
                sql_error_rate=float(m.get("sql_error_rate", 0)),
                heal_rate=float(m.get("heal_rate", 0)),
                chart_rate=float(m.get("chart_rate", 0)),
                avg_latency_ms=m.get("avg_latency_ms", 0),
                p95_latency_ms=m.get("p95_latency_ms", 0),
                avg_tokens=m.get("avg_tokens", 0),
            )
        )
    lines.extend(["", "## 二、失败用例明细", ""])
    failures = 0
    for item in configs:
        index = int(item.get("index", 0))
        failed = [detail for detail in detail_by_config.get(index, []) if detail.get("failure_reason")]
        if not failed:
            continue
        lines.append(f"### {item.get('label', '')}")
        lines.append("")
        for detail in failed:
            failures += 1
            lines.append(f"- **问题**：{detail.get('question', '')}")
            lines.append(f"  - 期望关键词：{detail.get('expected_keywords') or '（无）'}")
            lines.append(f"  - 期望图表：{'是' if detail.get('expected_chart') else '否'}")
            lines.append(f"  - 实际回答摘要：{(detail.get('answer') or '')[:200] or '（空）'}")
            lines.append(f"  - 失败原因：{detail.get('failure_reason', '')}")
        lines.append("")
    if failures == 0:
        lines.append("本次评测没有失败用例。")
        lines.append("")
    lines.append("> 分析结果仅供参考，评测指标仅反映当前配置在该数据集上的表现。")
    return "\n".join(lines)
