import { useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { api } from '../api';
import UploadBox from '../components/UploadBox';
import type { Dataset } from '../types';

export default function DatasetList() {
  const [datasets, setDatasets] = useState<Dataset[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const navigate = useNavigate();

  const load = async () => {
    try {
      setDatasets(await api.listDatasets());
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    void load();
  }, []);

  const remove = async (dataset: Dataset) => {
    if (!window.confirm(`确定删除数据集「${dataset.name}」？相关会话与评测也会一并删除。`)) {
      return;
    }
    try {
      await api.deleteDataset(dataset.id);
      setDatasets((prev) => prev.filter((item) => item.id !== dataset.id));
    } catch (err) {
      setError((err as Error).message);
    }
  };

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-end justify-between gap-2">
        <div>
          <h1 className="text-lg font-semibold text-neutral-900">数据集</h1>
          <p className="text-xs text-neutral-500">
            支持 CSV / XLSX，单文件最多 200000 行，首行为列名
          </p>
        </div>
      </div>

      <UploadBox onUploaded={(dataset) => setDatasets((prev) => [dataset, ...prev])} />

      {error ? (
        <div className="rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-xs text-red-700">
          {error}
        </div>
      ) : null}

      {loading ? (
        <p className="text-sm text-neutral-400">加载中…</p>
      ) : datasets.length === 0 ? (
        <div className="card px-6 py-12 text-center text-sm text-neutral-400">
          还没有数据集，先上传一个 CSV 或 XLSX 文件吧
        </div>
      ) : (
        <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
          {datasets.map((dataset) => (
            <div key={dataset.id} className="card flex flex-col p-4">
              <button
                type="button"
                className="text-left"
                onClick={() => navigate(`/datasets/${dataset.id}`)}
              >
                <h3 className="truncate text-sm font-semibold text-neutral-900">{dataset.name}</h3>
                <p className="mt-1 text-xs text-neutral-500">
                  {dataset.row_count} 行 · {dataset.column_count} 列
                </p>
                <p className="mt-0.5 truncate text-[11px] text-neutral-400">
                  {dataset.original_filename}
                </p>
              </button>
              <div className="mt-3 flex flex-wrap gap-2">
                <button
                  type="button"
                  className="btn-primary !px-2.5 !py-1 text-xs"
                  onClick={() => navigate(`/analysis/${dataset.id}`)}
                >
                  开始分析
                </button>
                <button
                  type="button"
                  className="btn-ghost !px-2.5 !py-1 text-xs"
                  onClick={() => navigate(`/datasets/${dataset.id}`)}
                >
                  预览
                </button>
                <button
                  type="button"
                  className="btn-danger ml-auto !px-2.5 !py-1 text-xs"
                  onClick={() => remove(dataset)}
                >
                  删除
                </button>
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
