"""数据集服务：文件解析、列清洗、写入独立 SQLite、预览与删除。"""

from __future__ import annotations

import csv
import io
import json
import sqlite3
import uuid
from collections.abc import Iterable
from pathlib import Path
from typing import Any

import pandas as pd
from openpyxl import load_workbook

from ..config import settings
from ..models import Dataset, User
from ..schemas import ApiError
from sqlalchemy.orm import Session

TABLE_NAME = "t_data"
SUPPORTED_SUFFIXES = {".csv", ".xlsx"}


def sqlite_uri(path: str | Path, mode: str = "ro") -> str:
    """生成 SQLite 只读 URI（对中文与空格路径安全）。"""
    return f"{Path(path).resolve().as_uri()}?mode={mode}"


def clean_columns(columns: Iterable[Any]) -> list[str]:
    """列名清洗：去空格、空名补 col_i、重名追加 _2/_3。"""
    cleaned: list[str] = []
    seen: dict[str, int] = {}
    for index, raw in enumerate(columns):
        name = "" if raw is None else str(raw).strip()
        if not name or name.lower().startswith("unnamed:"):
            name = f"col_{index}"
        if name in seen:
            seen[name] += 1
            name = f"{name}_{seen[name]}"
        else:
            seen[name] = 1
        cleaned.append(name)
    return cleaned


def _read_raw_headers(path: Path, text: str | None = None) -> list[Any]:
    """读取原始表头（不经 pandas 自动给重名加 .1）。"""
    if path.suffix.lower() == ".csv" and text is not None:
        try:
            return next(csv.reader(io.StringIO(text)))
        except (StopIteration, csv.Error):
            return []
    workbook = load_workbook(path, read_only=True, data_only=True)
    try:
        sheet = workbook.worksheets[0]
        first_row = next(sheet.iter_rows(min_row=1, max_row=1, values_only=True), None)
        return list(first_row) if first_row else []
    finally:
        workbook.close()


def _read_dataframe(path: Path) -> tuple[pd.DataFrame, list[Any]]:
    """读取 CSV（自动尝 UTF-8 / GBK）或 XLSX 第一个 sheet，同时返回原始表头。"""
    if path.suffix.lower() == ".csv":
        last_error: Exception | None = None
        for encoding in ("utf-8-sig", "utf-8", "gbk"):
            try:
                text = path.read_text(encoding=encoding)
            except UnicodeDecodeError as exc:
                last_error = exc
                continue
            if not text.strip():
                raise ApiError("CSV 文件内容为空", status_code=400, code=2002)
            try:
                frame = pd.read_csv(io.StringIO(text))
            except pd.errors.EmptyDataError as exc:
                raise ApiError("CSV 文件内容为空", status_code=400, code=2002) from exc
            except pd.errors.ParserError as exc:
                raise ApiError(f"CSV 解析失败：{exc}", status_code=400, code=2003) from exc
            return frame, _read_raw_headers(path, text)
        raise ApiError(
            "CSV 编码无法识别（已尝试 UTF-8 / GBK）", status_code=400, code=2004
        ) from last_error
    try:
        frame = pd.read_excel(path, sheet_name=0, engine="openpyxl")
        headers = _read_raw_headers(path)
    except ApiError:
        raise
    except Exception as exc:  # openpyxl 抛出的异常类型较杂
        raise ApiError(f"Excel 解析失败：{exc}", status_code=400, code=2005) from exc
    return frame, headers


def _dtype_label(series: pd.Series) -> str:
    """把 pandas dtype 归一为 SQLite 存储类型。"""
    dtype = series.dtype
    if pd.api.types.is_integer_dtype(dtype) or pd.api.types.is_bool_dtype(dtype):
        return "INTEGER"
    if pd.api.types.is_float_dtype(dtype):
        return "REAL"
    return "TEXT"


def build_columns_meta(df: pd.DataFrame) -> list[dict[str, Any]]:
    """构造列信息：[{name, dtype, sample}]。"""
    meta: list[dict[str, Any]] = []
    for column in df.columns:
        series = df[column]
        samples: list[str] = []
        for value in series.dropna().head(2):
            samples.append(str(value))
        meta.append({"name": str(column), "dtype": _dtype_label(series), "sample": samples})
    return meta


def _serialize_rows(df: pd.DataFrame) -> list[list[Any]]:
    """把 DataFrame 转成可 JSON 序列化的二维数组，空值为 None。"""
    rows: list[list[Any]] = []
    for record in df.itertuples(index=False, name=None):
        row: list[Any] = []
        for value in record:
            if value is None or (not isinstance(value, str) and pd.isna(value)):
                row.append(None)
            elif hasattr(value, "item"):
                row.append(value.item())
            else:
                row.append(value)
        rows.append(row)
    return rows


def create_dataset(
    db: Session, user: User, name: str, original_filename: str, content: bytes
) -> Dataset:
    """保存上传文件、解析并写入 dataset 专属 SQLite，返回数据集记录。"""
    suffix = Path(original_filename).suffix.lower()
    if suffix not in SUPPORTED_SUFFIXES:
        raise ApiError("仅支持 .csv 与 .xlsx 文件", status_code=400, code=2006)
    if not content:
        raise ApiError("上传文件为空", status_code=400, code=2007)

    settings.ensure_dirs()
    stored_path = settings.uploads_dir / f"{uuid.uuid4().hex}{suffix}"
    stored_path.write_bytes(content)

    try:
        df, raw_headers = _read_dataframe(stored_path)
    except Exception:
        stored_path.unlink(missing_ok=True)
        raise
    if df.empty:
        stored_path.unlink(missing_ok=True)
        raise ApiError("数据表为空，未读取到任何行", status_code=400, code=2008)
    if len(df) > settings.max_upload_rows:
        stored_path.unlink(missing_ok=True)
        raise ApiError(
            f"数据行数 {len(df)} 超过上限 {settings.max_upload_rows} 行",
            status_code=400,
            code=2009,
        )

    cleaned = clean_columns(raw_headers)
    df.columns = cleaned if len(cleaned) == len(df.columns) else clean_columns(df.columns)
    columns_meta = build_columns_meta(df)

    dataset = Dataset(
        user_id=user.id,
        name=(name.strip() or Path(original_filename).stem or "未命名数据集"),
        original_filename=original_filename,
        table_name=TABLE_NAME,
        file_path=str(stored_path),
        db_path="",
        row_count=int(len(df)),
        columns_json=json.dumps(columns_meta, ensure_ascii=False),
    )
    db.add(dataset)
    db.flush()  # 先拿到自增 id，用于生成 db 文件名

    db_path = settings.datasets_dir / f"{dataset.id}.db"
    connection = sqlite3.connect(db_path)
    try:
        df.to_sql(TABLE_NAME, connection, index=False, if_exists="replace")
        connection.commit()
    finally:
        connection.close()

    dataset.db_path = str(db_path)
    db.commit()
    db.refresh(dataset)
    return dataset


def get_dataset(db: Session, user: User, dataset_id: int) -> Dataset:
    """按 id 取数据集并校验归属。"""
    dataset = db.get(Dataset, dataset_id)
    if dataset is None or dataset.user_id != user.id:
        raise ApiError("数据集不存在", status_code=404, code=3001)
    return dataset


def dataset_detail(dataset: Dataset) -> dict[str, Any]:
    """数据集详情响应体。"""
    columns = json.loads(dataset.columns_json or "[]")
    return {
        "id": dataset.id,
        "name": dataset.name,
        "original_filename": dataset.original_filename,
        "row_count": dataset.row_count,
        "column_count": len(columns),
        "columns": columns,
        "created_at": dataset.created_at,
    }


def preview_dataset(dataset: Dataset, limit: int) -> dict[str, Any]:
    """读取前 N 行数据。"""
    limit = max(1, min(int(limit), 1000))
    connection = sqlite3.connect(sqlite_uri(dataset.db_path), uri=True)
    try:
        df = pd.read_sql_query(f"SELECT * FROM {TABLE_NAME} LIMIT {limit}", connection)
    finally:
        connection.close()
    columns = json.loads(dataset.columns_json or "[]")
    dtype_map = {item["name"]: item.get("dtype", "TEXT") for item in columns}
    return {
        "columns": [{"name": str(c), "dtype": dtype_map.get(str(c), "TEXT")} for c in df.columns],
        "rows": _serialize_rows(df),
        "total": dataset.row_count,
    }


def delete_dataset(db: Session, dataset: Dataset) -> None:
    """删除数据集记录、上传文件与数据集数据库文件。"""
    Path(dataset.file_path).unlink(missing_ok=True)
    Path(dataset.db_path).unlink(missing_ok=True)
    db.delete(dataset)
    db.commit()
