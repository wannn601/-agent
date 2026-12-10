import { useEffect, useState } from 'react';
import { Link, useParams } from 'react-router-dom';
import { api } from '../api';
import DataTable from '../components/DataTable';
import type { Dataset, PreviewData } from '../types';

export default function DatasetDetail() {
  const { id } = useParams();
  const datasetId = Number(id);
  const [dataset, setDataset] = useState<Dataset | null>(null);
  const [preview, setPreview] = useState<PreviewData | null>(null);
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    let cancelled = false;
    const load = async () => {
      try {
        const [detail, rows] = await Promise.all([
          api.getDataset(datasetId),
          api.previewDataset(datasetId, 100),
        ]);
        if (!cancelled) {
          setDataset(detail);
          setPreview(rows);
        }
      } catch (err) {
        if (!cancelled) {
          setError((err as Error).message);
        }
      } finally {
        if (!cancelled) {
          setLoading(false);
        }
      }
    };
    void load();
    return () => {
      cancelled = true;
    };
  }, [datasetId]);

  if (loading) {
    return <p className="text-sm text-neutral-400">加载中…</p>;
  }
  if (error || !dataset) {
    return <p className="text-sm text-red-600">{error || '数据集不存在'}</p>;
  }

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-lg font-semibold text-neutral-900">{dataset.name}</h1>
          <p className="text-xs text-neutral-500">
            {dataset.row_count} 行 · {dataset.column_count} 列 · {dataset.original_filename}
          </p>
        </div>
        <div className="flex gap-2">
          <Link to="/datasets" className="btn-ghost">
            返回列表
          </Link>
          <Link to={`/eval/${dataset.id}`} className="btn-ghost">
            评测
          </Link>
          <Link to={`/analysis/${dataset.id}`} className="btn-primary">
            开始分析
          </Link>
        </div>
      </div>

      <div className="card p-4">
        <h2 className="section-title mb-2">列信息</h2>
        <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-3">
          {dataset.columns.map((column) => (
            <div key={column.name} className="rounded-lg border border-neutral-200 px-3 py-2">
              <p className="text-sm font-medium text-neutral-800">{column.name}</p>
              <p className="text-[11px] text-neutral-400">{column.dtype}</p>
              <p className="mt-1 truncate text-xs text-neutral-500">
                样例：{column.sample.length > 0 ? column.sample.join('、') : '无'}
              </p>
            </div>
          ))}
        </div>
      </div>

      <div className="card p-4">
        <div className="mb-2 flex items-center justify-between">
          <h2 className="section-title">数据预览</h2>
          <span className="text-xs text-neutral-400">最多显示前 100 行</span>
        </div>
        {preview ? (
          <DataTable
            columns={preview.columns.map((column) => column.name)}
            columnTypes={preview.columns.map((column) => column.dtype)}
            rows={preview.rows}
            initRows={100}
          />
        ) : (
          <p className="text-xs text-neutral-400">暂无数据</p>
        )}
      </div>
    </div>
  );
}
