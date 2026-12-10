"""会话接口：列表、详情、删除。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import get_db
from ..deps import get_current_user
from ..models import AgentRun, AnalysisSession, User
from ..schemas import ApiError, ok

router = APIRouter(prefix="/sessions", tags=["会话"])


@router.get("")
def list_sessions(
    dataset_id: int | None = Query(None),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    """会话列表，含最近问题与状态。"""
    query = select(AnalysisSession).where(AnalysisSession.user_id == user.id)
    if dataset_id is not None:
        query = query.where(AnalysisSession.dataset_id == dataset_id)
    sessions = db.scalars(query.order_by(AnalysisSession.updated_at.desc(), AnalysisSession.id.desc())).all()
    items = []
    for session in sessions:
        last_run = db.scalar(
            select(AgentRun)
            .where(AgentRun.session_id == session.id)
            .order_by(AgentRun.id.desc())
            .limit(1)
        )
        items.append(
            {
                "id": session.id,
                "dataset_id": session.dataset_id,
                "title": session.title,
                "created_at": session.created_at,
                "updated_at": session.updated_at,
                "last_question": last_run.question if last_run else "",
                "last_status": last_run.status if last_run else "",
            }
        )
    return ok(items)


@router.get("/{session_id}")
def get_session(
    session_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    """会话详情，含历史运行列表。"""
    session = db.get(AnalysisSession, session_id)
    if session is None or session.user_id != user.id:
        raise ApiError("会话不存在", status_code=404, code=5001)
    runs = db.scalars(
        select(AgentRun).where(AgentRun.session_id == session.id).order_by(AgentRun.id)
    ).all()
    return ok(
        {
            "id": session.id,
            "dataset_id": session.dataset_id,
            "title": session.title,
            "created_at": session.created_at,
            "updated_at": session.updated_at,
            "runs": [
                {
                    "id": run.id,
                    "question": run.question,
                    "status": run.status,
                    "answer": run.answer,
                    "step_count": run.step_count,
                    "latency_ms": run.latency_ms,
                    "created_at": run.created_at,
                }
                for run in runs
            ],
        }
    )


@router.delete("/{session_id}")
def delete_session(
    session_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    """删除会话及其所有运行（外键级联）。"""
    session = db.get(AnalysisSession, session_id)
    if session is None or session.user_id != user.id:
        raise ApiError("会话不存在", status_code=404, code=5001)
    db.delete(session)
    db.commit()
    return ok({"deleted": True})
