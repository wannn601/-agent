import { Fragment, useCallback, useEffect, useRef, useState } from 'react';
import { Link, useParams } from 'react-router-dom';
import { api } from '../api';
import type { Dataset, EvalCase, EvalRunDetail, EvalRunListItem } from '../types';

const percent = (value: number | undefined) => `${Math.round((value ?? 0) * 100)}%`;

export default function Eval() {
  const { datasetId: datasetIdParam } = useParams();
  const datasetId = Number(datasetIdParam);

  const [dataset, setDataset] = useState<Dataset | null>(null);
  const [cases, setCases] = useState<EvalCase[]>([]);
  const [runs, setRuns] = useState<EvalRunListItem[]>([]);
  const [detail, setDetail] = useState<EvalRunDetail | null>(null);
  const [selectedRunId, setSelectedRunId] = useState<number | null>(null);
  const [expandedConfig, setExpandedConfig] = useState<number | null>(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [showCases, setShowCases] = useState(false);
  const fileRef = useRef<HTMLInputElement>(null);

  const loadRuns = useCallback(async () => {
    try {
      const list = await api.listEvalRuns(datasetId);
      setRuns(list);
      return list;
    } catch (err) {
      setError((err as Error).message);
      return [];
    }
  }, [datasetId]);

  const loadDetail = useCallback(async (evalRunId: number) => {
    try {
      setDetail(await api.getEvalRun(evalRunId));
    } catch (err) {
      setError((err as Error).message);
    }
  }, []);

  useEffect(() => {
    const load = async () => {
      try {
        const [datasetDetail, caseList, runList] = await Promise.all([
          api.getDataset(datasetId),
          api.listEvalCases(datasetId),
          api.listEvalRuns(datasetId),
        ]);
        setDataset(datasetDetail);
        setCases(caseList);
        setRuns(runList);
        if (runList.length > 0) {
          setSelectedRunId(runList[0].id);
          void loadDetail(runList[0].id);
        }
      } catch (err) {
        setError((err as Error).message);
      }
    };
    void load();
  }, [datasetId, loadDetail]);

  useEffect(() => {
    if (!detail || detail.status !== 'running') {
      return undefined;
    }
    const timer = window.setInterval(() => {
      void loadDetail(detail.id);
      void loadRuns();
    }, 2000);
    return () => window.clearInterval(timer);
  }, [detail?.id, detail?.status, loadDetail, loadRuns]);

  const importCases = async (file: File | null) => {
    if (!file) {
      return;
    }
    setBusy(true);
    setError('');
    try {
      const result = await api.importEvalCases(datasetId, file);
      setCases(await api.listEvalCases(datasetId));
      window.alert(`成功导入 ${result.imported} 条用例`);
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
      if (fileRef.current) {
        fileRef.current.value = '';
      }
    }
  };

  const startEval = async () => {
    if (cases.length === 0) {
      setError('请先导入评测用例');
      return;
    }
    setBusy(true);
    setError('');
    try {
      const result = await api.startEval(datasetId);
      setSelectedRunId(result.eval_run_id);
      setExpandedConfig(null);
      await loadDetail(result.eval_run_id);
      await loadRuns();
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const selectRun = async (evalRunId: number) => {
    setSelectedRunId(evalRunId);
    setExpandedConfig(null);
    await loadDetail(evalRunId);
  };

  const exportReport = async () => {
    if (!detail) {
      return;
    }
    try {
      await api.exportEvalReport(detail.id);
    } catch (err) {
      setError((err as Error).message);
    }
  };

  const sortedConfigs = [...(detail?.configs ?? [])].sort(
    (left, right) => (right.metrics?.success_rate ?? 0) - (left.metrics?.success_rate ?? 0),
  );
  const progress = detail?.progress ?? {};
  const done = progress.done ?? 0;
  const total = progress.total ?? 0;

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-lg font-semibold text-neutral-900">评测 · {dataset?.name || ''}</h1>
          <p className="text-xs text-neutral-500">
            对比 4 组配置：先规划 / 直接执行 × 自愈开 / 自愈关
          </p>
        </div>
        <div className="flex gap-2">
          <Link to={`/datasets/${datasetId}`} className="btn-ghost">
            返回数据集
          </Link>
          <Link to={`/analysis/${datasetId}`} className="btn-ghost">
            去分析
          </Link>
        </div>
      </div>

      {error ? (
        <div className="rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-xs text-red-700">
          {error}
        </div>
      ) : null}

      <div className="card p-4">
        <div className="flex flex-wrap items-center gap-3">
          <span className="text-sm text-neutral-600">测试用例：{cases.length} 条</span>
          <button type="button" className="btn-ghost" onClick={() => setShowCases(!showCases)}>
            {showCases ? '收起用例' : '查看用例'}
          </button>
          <input
            ref={fileRef}
            type="file"
            accept=".csv"
            className="hidden"
            onChange={(event) => void importCases(event.target.files?.[0] ?? null)}
          />
          <button type="button" className="btn-ghost" disabled={busy} onClick={() => fileRef.current?.click()}>
            导入 CSV 用例
          </button>
          <button type="button" className="btn-primary" disabled={busy || cases.length === 0} onClick={() => void startEval()}>
            {busy ? '提交中…' : '启动评测'}
          </button>
          <span className="text-xs text-neutral-400">
            CSV 列：question, expected_keywords（用 | 分隔）, expected_chart, difficulty
          </span>
        </div>
        {showCases ? (
          <div className="mt-3 max-h-60 overflow-y-auto rounded-lg border border-neutral-200">
            <table className="min-w-full text-xs">
              <thead className="bg-neutral-50">
                <tr>
                  <th className="px-3 py-2 text-left font-medium text-neutral-600">问题</th>
                  <th className="px-3 py-2 text-left font-medium text-neutral-600">期望关键词</th>
                  <th className="px-3 py-2 text-left font-medium text-neutral-600">期望图表</th>
                  <th className="px-3 py-2 text-left font-medium text-neutral-600">难度</th>
                </tr>
              </thead>
              <tbody>
                {cases.map((item) => (
                  <tr key={item.id} className="border-t border-neutral-100">
                    <td className="px-3 py-1.5 text-neutral-700">{item.question}</td>
                    <td className="px-3 py-1.5 text-neutral-500">{item.expected_keywords || '—'}</td>
                    <td className="px-3 py-1.5 text-neutral-500">{item.expected_chart ? '是' : '否'}</td>
                    <td className="px-3 py-1.5 text-neutral-500">{item.difficulty}</td>
                  </tr>
                ))}
                {cases.length === 0 ? (
                  <tr>
                    <td className="px-3 py-3 text-neutral-400" colSpan={4}>
                      还没有用例，请导入 eval/dataset.sample.csv
                    </td>
                  </tr>
                ) : null}
              </tbody>
            </table>
          </div>
        ) : null}
      </div>

      {runs.length > 0 ? (
        <div className="flex flex-wrap items-center gap-2 text-xs text-neutral-500">
          <span>历史评测：</span>
          {runs.map((run) => (
            <button
              key={run.id}
              type="button"
              onClick={() => void selectRun(run.id)}
              className={`rounded-full border px-2.5 py-1 ${
                selectedRunId === run.id
                  ? 'border-accent-300 bg-accent-50 text-accent-700'
                  : 'border-neutral-200 bg-white hover:bg-neutral-50'
              }`}
            >
              #{run.id} · {run.status}
            </button>
          ))}
        </div>
      ) : null}

      {detail ? (
        <div className="card p-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <p className="section-title">评测 #{detail.id}</p>
              <p className="text-xs text-neutral-400">
                状态：{detail.status} · 进度 {done}/{total}
              </p>
            </div>
            <button
              type="button"
              className="btn-ghost"
              disabled={detail.status !== 'done'}
              onClick={() => void exportReport()}
            >
              导出 Markdown 报表
            </button>
          </div>
          <div className="mt-3 h-2 overflow-hidden rounded-full bg-neutral-100">
            <div
              className="h-full rounded-full bg-accent-500 transition-all"
              style={{ width: `${total > 0 ? Math.min(100, (done / total) * 100) : 0}%` }}
            />
          </div>
          {detail.error ? <p className="mt-2 text-xs text-red-600">{detail.error}</p> : null}

          {sortedConfigs.length > 0 ? (
            <div className="mt-4 overflow-x-auto">
              <table className="min-w-full text-xs">
                <thead className="bg-neutral-50 text-neutral-600">
                  <tr>
                    <th className="px-3 py-2 text-left font-medium">配置</th>
                    <th className="px-3 py-2 text-right font-medium">成功率</th>
                    <th className="px-3 py-2 text-right font-medium">平均步数</th>
                    <th className="px-3 py-2 text-right font-medium">SQL 报错率</th>
                    <th className="px-3 py-2 text-right font-medium">自愈率</th>
                    <th className="px-3 py-2 text-right font-medium">图表率</th>
                    <th className="px-3 py-2 text-right font-medium">平均耗时</th>
                    <th className="px-3 py-2 text-right font-medium">P95 耗时</th>
                    <th className="px-3 py-2 text-right font-medium">平均 tokens</th>
                  </tr>
                </thead>
                <tbody>
                  {sortedConfigs.map((config) => {
                    const metrics = config.metrics || {};
                    const failures = detail.results.filter(
                      (item) => item.config_index === config.index && !item.success,
                    );
                    return (
                      <Fragment key={config.index}>
                        <tr
                          className="cursor-pointer border-t border-neutral-100 hover:bg-neutral-50"
                          onClick={() =>
                            setExpandedConfig(expandedConfig === config.index ? null : config.index)
                          }
                        >
                          <td className="px-3 py-2 text-neutral-700">{config.label}</td>
                          <td className="px-3 py-2 text-right font-medium text-neutral-800">
                            {percent(metrics.success_rate)}
                          </td>
                          <td className="px-3 py-2 text-right">{metrics.avg_steps ?? 0}</td>
                          <td className="px-3 py-2 text-right">{percent(metrics.sql_error_rate)}</td>
                          <td className="px-3 py-2 text-right">{percent(metrics.heal_rate)}</td>
                          <td className="px-3 py-2 text-right">{percent(metrics.chart_rate)}</td>
                          <td className="px-3 py-2 text-right">{metrics.avg_latency_ms ?? 0} ms</td>
                          <td className="px-3 py-2 text-right">{metrics.p95_latency_ms ?? 0} ms</td>
                          <td className="px-3 py-2 text-right">{metrics.avg_tokens ?? 0}</td>
                        </tr>
                        {expandedConfig === config.index ? (
                          <tr key={`${config.index}-detail`} className="border-t border-neutral-100 bg-neutral-50">
                            <td className="px-3 py-3" colSpan={9}>
                              {failures.length === 0 ? (
                                <p className="text-xs text-emerald-600">该配置下没有失败用例</p>
                              ) : (
                                <div className="space-y-2">
                                  {failures.map((item) => (
                                    <div key={item.id} className="rounded-lg border border-red-100 bg-white p-2">
                                      <p className="text-xs font-medium text-neutral-800">{item.question}</p>
                                      <p className="mt-0.5 text-[11px] text-neutral-500">
                                        期望关键词：{item.expected_keywords || '—'} · 命中率：
                                        {percent(item.hit_rate)} · {item.failure_reason}
                                      </p>
                                      <p className="mt-0.5 line-clamp-2 text-[11px] text-neutral-500">
                                        实际回答：{item.answer || '（空）'}
                                      </p>
                                    </div>
                                  ))}
                                </div>
                              )}
                            </td>
                          </tr>
                        ) : null}
                      </Fragment>
                    );
                  })}
                </tbody>
              </table>
            </div>
          ) : (
            <p className="mt-4 text-xs text-neutral-400">
              评测正在准备中，配置指标会在每组跑完后出现…
            </p>
          )}
        </div>
      ) : (
        <div className="card px-6 py-12 text-center text-sm text-neutral-400">
          还没有评测记录，导入用例后点击“启动评测”
        </div>
      )}
    </div>
  );
}
