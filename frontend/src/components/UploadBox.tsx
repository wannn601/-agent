import { useRef, useState } from 'react';
import { api } from '../api';
import type { Dataset } from '../types';

interface UploadBoxProps {
  onUploaded: (dataset: Dataset) => void;
}

export default function UploadBox({ onUploaded }: UploadBoxProps) {
  const [file, setFile] = useState<File | null>(null);
  const [name, setName] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [dragging, setDragging] = useState(false);
  const inputRef = useRef<HTMLInputElement>(null);

  const pick = (candidate: File | null) => {
    if (!candidate) {
      return;
    }
    if (!/\.(csv|xlsx)$/i.test(candidate.name)) {
      setError('仅支持 .csv 与 .xlsx 文件');
      return;
    }
    setError('');
    setFile(candidate);
    if (!name) {
      setName(candidate.name.replace(/\.(csv|xlsx)$/i, ''));
    }
  };

  const submit = async () => {
    if (!file) {
      setError('请先选择文件');
      return;
    }
    setBusy(true);
    setError('');
    try {
      const dataset = await api.uploadDataset(file, name.trim());
      setFile(null);
      setName('');
      onUploaded(dataset);
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="card p-4">
      <div
        className={`flex flex-col items-center justify-center rounded-lg border-2 border-dashed px-4 py-8 text-center transition ${
          dragging ? 'border-accent-500 bg-accent-50' : 'border-neutral-200 bg-neutral-50'
        }`}
        onDragOver={(event) => {
          event.preventDefault();
          setDragging(true);
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={(event) => {
          event.preventDefault();
          setDragging(false);
          pick(event.dataTransfer.files?.[0] ?? null);
        }}
      >
        <p className="text-sm text-neutral-600">
          拖拽 CSV / XLSX 到这里，或
          <button
            type="button"
            className="mx-1 text-accent-600 hover:text-accent-700"
            onClick={() => inputRef.current?.click()}
          >
            选择文件
          </button>
        </p>
        <input
          ref={inputRef}
          type="file"
          accept=".csv,.xlsx"
          className="hidden"
          onChange={(event) => pick(event.target.files?.[0] ?? null)}
        />
        {file ? <p className="mt-2 text-xs text-neutral-500">已选择：{file.name}</p> : null}
      </div>
      <div className="mt-3 flex flex-col gap-2 sm:flex-row sm:items-center">
        <input
          className="input sm:max-w-xs"
          placeholder="数据集名称（可选）"
          value={name}
          onChange={(event) => setName(event.target.value)}
        />
        <button type="button" className="btn-primary" disabled={busy || !file} onClick={submit}>
          {busy ? '上传解析中…' : '上传数据集'}
        </button>
      </div>
      {error ? <p className="mt-2 text-xs text-red-600">{error}</p> : null}
    </div>
  );
}
