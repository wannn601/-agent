"""数据集接口。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, File, Form, Query, UploadFile
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import get_db
from ..deps import get_current_user
from ..models import Dataset, User
from ..schemas import ok
from ..services import dataset as dataset_service

router = APIRouter(prefix="/datasets", tags=["数据集"])


@router.post("")
def create_dataset(
    file: UploadFile = File(...),
    name: str = Form(""),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    """上传 CSV/XLSX 并建立可查询的数据集。"""
    content = file.file.read()
    dataset = dataset_service.create_dataset(
        db, user, name=name, original_filename=file.filename or "data.csv", content=content
    )
    return ok(dataset_service.dataset_detail(dataset))


@router.get("")
def list_datasets(
    db: Session = Depends(get_db), user: User = Depends(get_current_user)
) -> dict:
    """当前用户的数据集列表。"""
    items = db.scalars(
        select(Dataset).where(Dataset.user_id == user.id).order_by(Dataset.id.desc())
    ).all()
    return ok([dataset_service.dataset_detail(item) for item in items])


@router.get("/{dataset_id}")
def get_dataset(
    dataset_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    """数据集详情。"""
    dataset = dataset_service.get_dataset(db, user, dataset_id)
    return ok(dataset_service.dataset_detail(dataset))


@router.get("/{dataset_id}/preview")
def preview_dataset(
    dataset_id: int,
    limit: int = Query(100, ge=1, le=1000),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    """预览前 N 行。"""
    dataset = dataset_service.get_dataset(db, user, dataset_id)
    return ok(dataset_service.preview_dataset(dataset, limit))


@router.delete("/{dataset_id}")
def delete_dataset(
    dataset_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    """删除数据集及其文件。"""
    dataset = dataset_service.get_dataset(db, user, dataset_id)
    dataset_service.delete_dataset(db, dataset)
    return ok({"deleted": True})
