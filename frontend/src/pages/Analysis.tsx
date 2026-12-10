import { useCallback, useEffect, useRef, useState } from 'react';
import { Link, useParams } from 'react-router-dom';
import { api, streamRun } from '../api';
import ChartView from '../components/ChartView';
import Markdown from '../components/Markdown';
import Timeline from '../components/Timeline';
import type {
  Artifact,
  Dataset,
  RunDetail,
  RunStatus,
  RunStep,
  RunSummary,
  SessionItem,
} from '../types';

const TERMINAL: RunStatus[] = ['done', 'failed', 'cancelled'];

const statusLabel: Record<string, string> = {
  pending: '等待中',
  running: '运行中',
  waiting_confirm: '等待确认',
  done: '已完成',
  failed: '失败',
  cancelled: '已取消',
};

function upsertStep(list: RunStep[], incoming: RunStep): RunStep[] {
  const index = list.findIndex((item) => item.step_index === incoming.step_index);
  if (index === -1) {
    return [...list, incoming].sort((a, b) => a.step_index - b.step_index);
  }
  const next = [...list];
  next[index] = { ...next[index], ...incoming };
  return next;
}

interface ConfirmInfo {
  step_index: number;
  tool_name: string;
  tool_input: Record<string, unknown>;
}

export default function Analysis() {
  const { datasetId: datasetIdParam } = useParams();
  const datasetId = Number(datasetIdParam);

  const [dataset, setDataset] = useState<Dataset | null>(null);
  const [sessions, setSessions] = useState<SessionItem[]>([]);
  const [activeSession, setActiveSession] = useState<number | null>(null);
  const [runs, setRuns] = useState<RunSummary[]>([]);
  const [activeRunId, setActiveRunId] = useState<number | null>(null);
  const [timeline, setTimeline] = useState<RunStep[]>([]);
  const [artifacts, setArtifacts] = useState<Artifact[]>([]);
  const [plan, setPlan] = useState<string[]>([]);
  const [answer, setAnswer] = useState('');
  const [keyPoints, setKeyPoints] = useState<string[]>([]);
  const [runStatus, setRunStatus] = useState<RunStatus | 'idle'>('idle');
  const [confirmInfo, setConfirmInfo] = useState<ConfirmInfo | null>(null);
  const [feedback, setFeedback] = useState('');
  const [question, setQuestion] = useState('');
  const [confirmMode, setConfirmMode] = useState(false);
  const [error, setError] = useState('');
  const [asking, setAsking] = useState(false);

  const stopRef = useRef<(() => void) | null>(null);
  const runIdRef = useRef<number | null>(null);

  const refreshSessions = useCallback(async () => {
    try {
      setSessions(await api.listSessions(datasetId));
    } catch {
      // 会话列表刷新失败不阻塞主流程
    }
  }, [datasetId]);

  const applyDetail = useCallback((detail: RunDetail) => {
    setTimeline(detail.steps);
    setArtifacts(detail.artifacts);
    setPlan(detail.plan);
    setAnswer(detail.answer ?? '');
    setKeyPoints(detail.key_points);
    setRunStatus(detail.status);
    setError(detail.error ?? '');
  }, []);

  const refreshDetail = useCallback(
    async (runId: number) => {
      try {
        applyDetail(await api.getRun(runId));
      } catch {
        // 忽略刷新失败
      }
    },
    [applyDetail],
  );

  const connect = useCallback(
    (runId: number) => {
      stopRef.current?.();
      runIdRef.current = runId;
      setRunStatus('running');
      stopRef.current = streamRun(runId, {
        onEvent: (event, data) => {
          if (event === 'run_started') {
            setTimeline([]);
            setArtifacts([]);
            setPlan([]);
            setAnswer('');
            setKeyPoints([]);
            setError('');
            setConfirmInfo(null);
            setRunStatus('running');
            return;
          }
          if (event === 'plan') {
            setPlan(Array.isArray(data.plan) ? data.plan : []);
            return;
          }
          if (event === 'step') {
            setTimeline((prev) =>
              upsertStep(prev, {
                id: 0,
                step_index: Number(data.step_index),
                thought: data.thought || '',
                tool_name: data.tool_name || '',
                tool_input: data.tool_input || {},
                tool_output: '',
                status: 'success',
                duration_ms: 0,
                healed: false,
                pending: true,
              }),
            );
            return;
          }
          if (event === 'step_result') {
            setTimeline((prev) =>
              prev.map((item) =>
                item.step_index === Number(data.step_index)
                  ? {
                      ...item,
                      status: data.status,
                      tool_output: data.output || '',
                      duration_ms: Number(data.duration_ms) || 0,
                      pending: false,
                    }
                  : item,
              ),
            );
            return;
          }
          if (event === 'artifact') {
            setArtifacts((prev) =>
              prev.some((item) => item.id === data.artifact_id)
                ? prev
                : [
                    ...prev,
                    {
                      id: data.artifact_id,
                      type: data.type,
                      title: data.title,
                      content: data.content,
                    },
                  ],
            );
            return;
          }
          if (event === 'awaiting_confirm') {
            setRunStatus('waiting_confirm');
            setConfirmInfo({
              step_index: Number(data.step_index),
              tool_name: data.tool_name || '',
              tool_input: data.tool_input || {},
            });
            return;
          }
          if (event === 'final') {
            setAnswer(data.answer || '');
            setKeyPoints(Array.isArray(data.key_points) ? data.key_points : []);
            setRunStatus('done');
            setConfirmInfo(null);
            return;
          }
          if (event === 'error') {
            setError(data.message || '运行失败');
            setRunStatus('failed');
            return;
          }
          if (event === 'run_cancelled') {
            setError(data.message || '运行已取消');
            setRunStatus('cancelled');
          }
        },
        onDone: () => {
          void refreshSessions();
          if (runIdRef.current !== null) {
            void refreshDetail(runIdRef.current);
          }
        },
        onError: (err) => {
          setError(err.message);
          setRunStatus('failed');
        },
      });
    },
    [refreshDetail, refreshSessions],
  );

  const resetRun = useCallback(() => {
    stopRef.current?.();
    stopRef.current = null;
    runIdRef.current = null;
    setActiveRunId(null);
    setTimeline([]);
    setArtifacts([]);
    setPlan([]);
    setAnswer('');
    setKeyPoints([]);
    setError('');
    setConfirmInfo(null);
    setRunStatus('idle');
  }, []);

  const selectSession = useCallback(
    async (sessionId: number) => {
      stopRef.current?.();
      stopRef.current = null;
      setActiveSession(sessionId);
      try {
        const detail = await api.getSession(sessionId);
        setRuns(detail.runs);
        if (detail.runs.length === 0) {
          resetRun();
          return;
        }
        const last = detail.runs[detail.runs.length - 1];
        setActiveRunId(last.id);
        runIdRef.current = last.id;
        const run = await api.getRun(last.id);
        applyDetail(run);
        if (!TERMINAL.includes(run.status)) {
          connect(last.id);
        }
      } catch (err) {
        setError((err as Error).message);
      }
    },
    [applyDetail, connect, resetRun],
  );

  useEffect(() => {
    let cancelled = false;
    const load = async () => {
      try {
        const [detail, sessionList] = await Promise.all([
          api.getDataset(datasetId),
          api.listSessions(datasetId),
        ]);
        if (cancelled) {
          return;
        }
        setDataset(detail);
        setSessions(sessionList);
        if (sessionList.length > 0) {
          void selectSession(sessionList[0].id);
        }
      } catch (err) {
        if (!cancelled) {
          setError((err as Error).message);
        }
      }
    };
    void load();
    return () => {
      cancelled = true;
      stopRef.current?.();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [datasetId]);

  const openRun = async (runId: number) => {
    stopRef.current?.();
    setActiveRunId(runId);
    runIdRef.current = runId;
    try {
      const run = await api.getRun(runId);
      applyDetail(run);
      if (!TERMINAL.includes(run.status)) {
        connect(runId);
      }
    } catch (err) {
      setError((err as Error).message);
    }
  };

  const startNewAnalysis = () => {
    resetRun();
    setActiveSession(null);
    setRuns([]);
  };

  const ask = async () => {
    const text = question.trim();
    if (!text || asking) {
      return;
    }
    setAsking(true);
    setError('');
    try {
      const res = await api.startRun({
        dataset_id: datasetId,
        question: text,
        session_id: activeSession ?? undefined,
        require_confirm: confirmMode,
      });
      setQuestion('');
      setActiveSession(res.session_id);
      setRuns([]);
      resetRun();
      setActiveRunId(res.run_id);
      connect(res.run_id);
      await refreshSessions();
      const detail = await api.getSession(res.session_id);
      setRuns(detail.runs);
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setAsking(false);
    }
  };

  const cancel = async () => {
    if (runIdRef.current === null) {
      return;
    }
    try {
      await api.cancelRun(runIdRef.current);
    } catch (err) {
      setError((err as Error).message);
    }
  };

  const confirm = async (approve: boolean) => {
    if (runIdRef.current === null) {
      return;
    }
    try {
      await api.confirmRun(runIdRef.current, approve, feedback.trim());
      setConfirmInfo(null);
      setFeedback('');
      setRunStatus('running');
    } catch (err) {
      setError((err as Error).message);
    }
  };

  const removeSession = async (sessionId: number) => {
    if (!window.confirm('确定删除该会话及其全部运行记录？')) {
      return;
    }
    try {
      await api.deleteSession(sessionId);
      await refreshSessions();
      if (activeSession === sessionId) {
        startNewAnalysis();
      }
    } catch (err) {
      setError((err as Error).message);
    }
  };

  const running = runStatus === 'running' || runStatus === 'waiting_confirm';

  return (
    <div className="grid gap-4 lg:grid-cols-[200px_minmax(0,1fr)] xl:grid-cols-[200px_minmax(0,1fr)_320px]">
      <aside className="card h-fit p-3">
        <div className="mb-2 flex items-center justify-between">
          <h3 className="section-title">会话</h3>
          <button type="button" className="text-xs text-accent-600" onClick={startNewAnalysis}>
            + 新分析
          </button>
        </div>
        <div className="max-h-[60vh] space-y-1 overflow-y-auto">
          {sessions.map((item) => (
            <div
              key={item.id}
              className={`group cursor-pointer rounded-lg px-2 py-1.5 text-xs ${
                activeSession === item.id
                  ? 'bg-accent-50 text-accent-700'
                  : 'text-neutral-600 hover:bg-neutral-50'
              }`}
              onClick={() => void selectSession(item.id)}
            >
              <div className="flex items-start justify-between gap-2">
                <span className="line-clamp-2">{item.title || item.last_question}</span>
                <button
                  type="button"
                  className="hidden shrink-0 text-neutral-400 hover:text-red-500 group-hover:inline"
                  onClick={(event) => {
                    event.stopPropagation();
                    void removeSession(item.id);
                  }}
                >
                  ×
                </button>
              </div>
              <p className="mt-0.5 text-[10px] text-neutral-400">
                {statusLabel[item.last_status] || item.last_status || '暂无运行'}
              </p>
            </div>
          ))}
          {sessions.length === 0 ? (
            <p className="px-2 text-xs text-neutral-400">还没有会话</p>
          ) : null}
        </div>
      </aside>

      <section className="min-w-0 space-y-4">
        <header className="flex flex-wrap items-end justify-between gap-2">
          <div>
            <h1 className="text-lg font-semibold text-neutral-900">
              {dataset?.name || '数据分析'}
            </h1>
            <p className="text-xs text-neutral-500">
              {dataset ? `${dataset.row_count} 行 · ${dataset.column_count} 列` : ''}
              {runStatus !== 'idle' ? ` · ${statusLabel[runStatus] || runStatus}` : ''}
            </p>
          </div>
          <div className="flex gap-2">
            <Link to={`/datasets/${datasetId}`} className="btn-ghost">
              数据预览
            </Link>
            <Link to={`/eval/${datasetId}`} className="btn-ghost">
              评测
            </Link>
          </div>
        </header>

        {runs.length > 1 ? (
          <div className="flex flex-wrap gap-1">
            {runs.map((run, index) => (
              <button
                key={run.id}
                type="button"
                onClick={() => void openRun(run.id)}
                className={`rounded-full border px-2.5 py-1 text-xs ${
                  activeRunId === run.id
                    ? 'border-accent-300 bg-accent-50 text-accent-700'
                    : 'border-neutral-200 bg-white text-neutral-500 hover:bg-neutral-50'
                }`}
              >
                第 {index + 1} 轮
              </button>
            ))}
          </div>
        ) : null}

        {error ? (
          <div className="rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-xs text-red-700">
            {error}
          </div>
        ) : null}

        {plan.length > 0 ? (
          <div className="card p-3">
            <p className="section-title mb-1">分析计划</p>
            <ol className="list-decimal space-y-0.5 pl-4 text-xs text-neutral-600">
              {plan.map((item, index) => (
                <li key={index}>{item}</li>
              ))}
            </ol>
          </div>
        ) : null}

        {activeSession === null && timeline.length === 0 ? (
          <div className="rounded-lg border border-dashed border-neutral-200 px-4 py-10 text-center text-sm text-neutral-400">
            在下方输入分析问题，Agent 会先规划再执行
          </div>
        ) : (
          <Timeline steps={timeline} />
        )}

        {confirmInfo ? (
          <div className="card border-amber-200 bg-amber-50 p-3">
            <p className="text-xs font-medium text-amber-800">
              即将执行「{confirmInfo.tool_name}」（步骤 {confirmInfo.step_index}），是否继续？
            </p>
            <pre className="mt-1 max-h-40 overflow-auto whitespace-pre-wrap rounded bg-white/70 p-2 text-[11px] text-neutral-600">
              {JSON.stringify(confirmInfo.tool_input, null, 2)}
            </pre>
            <input
              className="input mt-2 bg-white text-xs"
              placeholder="反馈（跳过时可说明原因，例如：不要用这个字段）"
              value={feedback}
              onChange={(event) => setFeedback(event.target.value)}
            />
            <div className="mt-2 flex gap-2">
              <button type="button" className="btn-primary" onClick={() => void confirm(true)}>
                继续
              </button>
              <button type="button" className="btn-ghost bg-white" onClick={() => void confirm(false)}>
                跳过
              </button>
            </div>
          </div>
        ) : null}

        {answer || keyPoints.length > 0 ? (
          <div className="card p-4">
            <p className="section-title mb-2">分析结论</p>
            <Markdown content={answer} />
            {keyPoints.length > 0 ? (
              <ul className="mt-3 list-disc space-y-1 border-t border-neutral-100 pt-3 pl-5 text-sm text-neutral-700">
                {keyPoints.map((point, index) => (
                  <li key={index}>{point}</li>
                ))}
              </ul>
            ) : null}
            <p className="mt-3 text-[11px] text-neutral-400">分析结果仅供参考</p>
          </div>
        ) : null}

        <div className="card p-3">
          <textarea
            className="input min-h-[84px] resize-y"
            placeholder="用自然语言提问，例如：分析销售额下滑的原因（Ctrl + Enter 发送）"
            value={question}
            onChange={(event) => setQuestion(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === 'Enter' && (event.ctrlKey || event.metaKey)) {
                event.preventDefault();
                void ask();
              }
            }}
          />
          <div className="mt-2 flex flex-wrap items-center justify-between gap-2">
            <label className="flex items-center gap-1.5 text-xs text-neutral-500">
              <input
                type="checkbox"
                checked={confirmMode}
                onChange={(event) => setConfirmMode(event.target.checked)}
              />
              每次工具调用前人工确认
            </label>
            <div className="flex gap-2">
              {running ? (
                <button type="button" className="btn-danger" onClick={() => void cancel()}>
                  取消运行
                </button>
              ) : null}
              <button
                type="button"
                className="btn-primary"
                disabled={asking || !question.trim()}
                onClick={() => void ask()}
              >
                {asking ? '提交中…' : '开始分析'}
              </button>
            </div>
          </div>
        </div>
      </section>

      <aside className="space-y-3 xl:sticky xl:top-20 xl:max-h-[calc(100vh-6rem)] xl:overflow-y-auto">
        <h3 className="section-title">产物</h3>
        {artifacts
          .filter((item) => item.type === 'chart')
          .map((item) => {
            const content = item.content as { option?: Record<string, any> };
            return content.option ? (
              <ChartView key={item.id} title={item.title} option={content.option} />
            ) : null;
          })}
        {artifacts
          .filter((item) => item.type !== 'chart')
          .map((item) => {
            const content = item.content as { size?: number; filename?: string };
            return (
              <div key={item.id} className="card p-3 text-xs text-neutral-600">
                📄 {content.filename || item.title}
                {typeof content.size === 'number' ? (
                  <span className="ml-1 text-neutral-400">（{content.size} 字节）</span>
                ) : null}
              </div>
            );
          })}
        {artifacts.length === 0 ? (
          <p className="text-xs text-neutral-400">运行后图表会显示在这里</p>
        ) : null}
      </aside>
    </div>
  );
}
