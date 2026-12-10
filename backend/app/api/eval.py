"""评测接口：用例导入、评测执行、结果与报表。"""

from __future__ import annotations

import io
import json
import threading
from typing import Any

import pandas as pd
from fastapi import APIRouter, Depends, File, Form, Query, UploadFile
from fastapi.responses import Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import get_db
from ..deps import get_current_user
from ..models import Dataset, EvalCase, EvalResult, EvalRun, User
from ..schemas import ApiError, EvalRunIn, ok
from ..services import dataset as dataset_service
from ..services.evaluator import DEFAULT_CONFIGS, export_markdown, run_evaluation

router = APIRouter(prefix="/eval", tags=["评测"])


def _read_cases(content: bytes) -> pd.DataFrame:
    """读取用例 CSV，兼容 UTF-8 / GBK。"""
    last_error: Exception | None = None
    for encoding in ("utf-8-sig", "gbk"):
        try:
            text = content.decode(encoding)
        except UnicodeDecodeError as exc:
            last_error = exc
            continue
        try:
            return pd.read_csv(io.StringIO(text))
        except pd.errors.ParserError as exc:
            raise ApiError(f"CSV 解析失败：{exc}", status_code=400, code=6001) from exc
    raise ApiError("用例 CSV 编码无法识别（已尝试 UTF-8 / GBK）", status_code=400, code=6002) from last_error


@router.post("/cases/import")
def import_cases(
    file: UploadFile = File(...),
    dataset_id: int = Form(...),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    """从 CSV 导入测试用例。"""
    dataset = dataset_service.get_dataset(db, user, dataset_id)
    frame = _read_cases(file.file.read())
    frame.columns = [str(column).strip() for column in frame.columns]
    if "question" not in frame.columns:
        raise ApiError("用例 CSV 缺少 question 列", status_code=400, code=6003)
    imported = 0
    for _, row in frame.iterrows():
        question = str(row.get("question") or "").strip()
        if not question or question.lower() == "nan":
            continue
        keywords = str(row.get("expected_keywords") or "").strip()
        expected_chart = str(row.get("expected_chart") or "0").strip()
        difficulty = str(row.get("difficulty") or "normal").strip() or "normal"
        db.add(
            EvalCase(
                dataset_id=dataset.id,
                question=question,
                expected_keywords="" if keywords.lower() == "nan" else keywords,
                expected_chart=1 if expected_chart in {"1", "true", "True"} else 0,
                difficulty=difficulty,
            )
        )
        imported += 1
    db.commit()
    return ok({"imported": imported})


@router.get("/cases")
def list_cases(
    dataset_id: int = Query(...),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    """用例列表。"""
    dataset = dataset_service.get_dataset(db, user, dataset_id)
    cases = db.scalars(
        select(EvalCase).where(EvalCase.dataset_id == dataset.id).order_by(EvalCase.id)
    ).all()
    return ok(
        [
            {
                "id": case.id,
                "question": case.question,
                "expected_keywords": case.expected_keywords,
                "expected_chart": bool(case.expected_chart),
                "difficulty": case.difficulty,
            }
            for case in cases
        ]
    )


@router.post("/run")
def start_eval(
    payload: EvalRunIn,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    """启动评测（默认 4 组配置），串行后台执行。"""
    dataset = dataset_service.get_dataset(db, user, payload.dataset_id)
    case_count = len(
        db.scalars(select(EvalCase).where(EvalCase.dataset_id == dataset.id)).all()
    )
    if case_count == 0:
        raise ApiError("请先导入评测用例", status_code=400, code=6004)
    configs = payload.configs or DEFAULT_CONFIGS
    for config in configs:
        config.setdefault("plan_first", True)
        config.setdefault("self_heal", True)
    eval_run = EvalRun(
        dataset_id=dataset.id,
        config_json=json.dumps(configs, ensure_ascii=False),
        metrics_json=json.dumps(
            {"progress": {"done": 0, "total": case_count * len(configs)}, "configs": []},
            ensure_ascii=False,
        ),
        status="running",
    )
    db.add(eval_run)
    db.commit()
    db.refresh(eval_run)
    threading.Thread(
        target=run_evaluation, args=(eval_run.id,), name=f"eval-{eval_run.id}", daemon=True
    ).start()
    return ok({"eval_run_id": eval_run.id, "case_count": case_count, "config_count": len(configs)})


@router.get("/runs")
def list_eval_runs(
    dataset_id: int = Query(...),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    """评测记录列表。"""
    dataset = dataset_service.get_dataset(db, user, dataset_id)
    runs = db.scalars(
        select(EvalRun).where(EvalRun.dataset_id == dataset.id).order_by(EvalRun.id.desc())
    ).all()
    items = []
    for run in runs:
        metrics = json.loads(run.metrics_json or "{}")
        items.append(
            {
                "id": run.id,
                "status": run.status,
                "created_at": run.created_at,
                "progress": metrics.get("progress", {}),
                "configs": metrics.get("configs", []),
            }
        )
    return ok(items)


def _load_eval_run(db: Session, user: User, eval_run_id: int) -> EvalRun:
    """加载评测并校验归属。"""
    eval_run = db.get(EvalRun, eval_run_id)
    if eval_run is None:
        raise ApiError("评测记录不存在", status_code=404, code=6005)
    dataset = db.get(Dataset, eval_run.dataset_id)
    if dataset is None or dataset.user_id != user.id:
        raise ApiError("评测记录不存在", status_code=404, code=6005)
    return eval_run


@router.get("/runs/{eval_run_id}")
def get_eval_run(
    eval_run_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    """评测明细与汇总。"""
    eval_run = _load_eval_run(db, user, eval_run_id)
    metrics = json.loads(eval_run.metrics_json or "{}")
    rows = db.execute(
        select(EvalResult, EvalCase)
        .join(EvalCase, EvalResult.case_id == EvalCase.id)
        .where(EvalResult.eval_run_id == eval_run.id)
        .order_by(EvalResult.id)
    ).all()
    results: list[dict[str, Any]] = []
    for result, case in rows:
        detail = json.loads(result.detail_json or "{}")
        results.append(
            {
                "id": result.id,
                "case_id": case.id,
                "agent_run_id": result.agent_run_id,
                "question": case.question,
                "expected_keywords": case.expected_keywords,
                "expected_chart": bool(case.expected_chart),
                "difficulty": case.difficulty,
                "config_index": detail.get("config_index", 0),
                "config": detail.get("config", {}),
                "success": bool(result.success),
                "steps": result.steps,
                "sql_error": bool(result.sql_error),
                "healed": bool(result.healed),
                "latency_ms": result.latency_ms,
                "tokens": result.tokens,
                "hit_rate": detail.get("hit_rate", 0),
                "has_chart": detail.get("has_chart", False),
                "answer": detail.get("answer", ""),
                "failure_reason": detail.get("failure_reason", ""),
            }
        )
    return ok(
        {
            "id": eval_run.id,
            "dataset_id": eval_run.dataset_id,
            "status": eval_run.status,
            "created_at": eval_run.created_at,
            "progress": metrics.get("progress", {}),
            "configs": metrics.get("configs", []),
            "results": results,
            "error": metrics.get("error"),
        }
    )


@router.get("/runs/{eval_run_id}/export")
def export_eval_run(
    eval_run_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Response:
    """导出 Markdown 评测报表。"""
    eval_run = _load_eval_run(db, user, eval_run_id)
    if eval_run.status != "done":
        raise ApiError("评测尚未完成，暂不能导出", status_code=400, code=6006)
    markdown = export_markdown(db, eval_run)
    filename = f"eval-report-{eval_run.id}.md"
    return Response(
        content=markdown.encode("utf-8"),
        media_type="text/markdown; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
