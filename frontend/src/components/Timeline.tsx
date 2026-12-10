import DataTable from './DataTable';
import type { RunStep } from '../types';

function parseJson(text: string): any | null {
  try {
    const value = JSON.parse(text);
    return value && typeof value === 'object' ? value : null;
  } catch {
    return null;
  }
}

const statusMeta: Record<string, { label: string; className: string }> = {
  success: { label: '成功', className: 'bg-emerald-50 text-emerald-700' },
  error: { label: '失败', className: 'bg-red-50 text-red-700' },
  skipped: { label: '已跳过', className: 'bg-amber-50 text-amber-700' },
  pending: { label: '执行中', className: 'bg-accent-50 text-accent-700' },
};

function SqlOutput({ output }: { output: string }) {
  const data = parseJson(output);
  if (!data || !Array.isArray(data.columns) || !Array.isArray(data.rows)) {
    return <pre className="overflow-x-auto whitespace-pre-wrap text-xs text-neutral-700">{output}</pre>;
  }
  return (
    <div>
      <DataTable columns={data.columns as string[]} rows={data.rows as (string | number | null)[][]} />
      <p className="mt-1 text-xs text-neutral-400">
        真实总行数：{String(data.row_count)}
        {data.truncated ? '（最多返回 50 行）' : ''}
      </p>
    </div>
  );
}

function PythonOutput({ output }: { output: string }) {
  const data = parseJson(output);
  if (!data) {
    return <pre className="overflow-x-auto whitespace-pre-wrap text-xs text-neutral-700">{output}</pre>;
  }
  return (
    <div className="space-y-2 text-xs">
      <div>
        <p className="mb-1 text-neutral-400">stdout</p>
        <pre className="max-h-60 overflow-auto whitespace-pre-wrap rounded bg-neutral-50 p-2 text-neutral-700">
          {String(data.stdout || '（无输出）')}
        </pre>
      </div>
      {data.stderr ? (
        <div>
          <p className="mb-1 text-neutral-400">stderr</p>
          <pre className="max-h-40 overflow-auto whitespace-pre-wrap rounded bg-red-50 p-2 text-red-700">
            {String(data.stderr)}
          </pre>
        </div>
      ) : null}
      <p className="text-neutral-400">
        沙箱模式：{String(data.mode)} · 退出码：{String(data.exit_code)}
      </p>
      {Array.isArray(data.files) && data.files.length > 0 ? (
        <p className="text-neutral-500">产物文件：{(data.files as string[]).join('、')}</p>
      ) : null}
      {Array.isArray(data.warnings) && data.warnings.length > 0 ? (
        <p className="text-amber-600">警告：{(data.warnings as string[]).join('；')}</p>
      ) : null}
    </div>
  );
}

function StepOutput({ step }: { step: RunStep }) {
  if (step.status === 'error') {
    return (
      <pre className="overflow-x-auto whitespace-pre-wrap rounded bg-red-50 p-2 text-xs text-red-700">
        {step.tool_output || step.error || '执行失败'}
      </pre>
    );
  }
  if (step.status === 'skipped') {
    return (
      <pre className="overflow-x-auto whitespace-pre-wrap rounded bg-amber-50 p-2 text-xs text-amber-700">
        {step.tool_output || '该步骤被跳过'}
      </pre>
    );
  }
  if (step.tool_name === 'run_sql') {
    return <SqlOutput output={step.tool_output} />;
  }
  if (step.tool_name === 'run_python') {
    return <PythonOutput output={step.tool_output} />;
  }
  return (
    <pre className="max-h-60 overflow-auto whitespace-pre-wrap text-xs text-neutral-600">
      {step.tool_output || '（无输出）'}
    </pre>
  );
}

function StepInput({ step }: { step: RunStep }) {
  const input = step.tool_input || {};
  if (step.tool_name === 'finish') {
    return <p className="text-xs text-neutral-400">已提交最终结论</p>;
  }
  if (step.tool_name === 'run_sql' && typeof input.sql === 'string') {
    return (
      <pre className="mt-1 overflow-x-auto whitespace-pre-wrap rounded bg-neutral-50 p-2 text-[11px] leading-5 text-neutral-700">
        {input.sql}
      </pre>
    );
  }
  if (step.tool_name === 'run_python' && typeof input.code === 'string') {
    return (
      <details className="mt-1">
        <summary className="cursor-pointer text-xs text-accent-600 hover:text-accent-700">
          查看代码
        </summary>
        <pre className="mt-1 max-h-72 overflow-auto rounded-lg bg-neutral-900 p-3 text-[11px] leading-5 text-neutral-100">
          {input.code}
        </pre>
      </details>
    );
  }
  return (
    <pre className="mt-1 overflow-x-auto whitespace-pre-wrap rounded bg-neutral-50 p-2 text-[11px] leading-5 text-neutral-600">
      {JSON.stringify(input, null, 2)}
    </pre>
  );
}

export default function Timeline({ steps }: { steps: RunStep[] }) {
  if (steps.length === 0) {
    return (
      <div className="rounded-lg border border-dashed border-neutral-200 px-4 py-10 text-center text-sm text-neutral-400">
        还没有执行步骤
      </div>
    );
  }
  return (
    <div className="space-y-3">
      {steps.map((step) => {
        const pending = step.pending === true;
        const meta = pending ? statusMeta.pending : statusMeta[step.status] || statusMeta.success;
        const border =
          step.status === 'error'
            ? 'border-l-red-400'
            : step.status === 'skipped'
              ? 'border-l-amber-400'
              : 'border-l-accent-500';
        return (
          <div key={`${step.step_index}-${step.id}`} className={`card border-l-4 ${border} p-3`}>
            <div className="flex flex-wrap items-center gap-2 text-xs text-neutral-500">
              <span className="font-semibold text-neutral-800">步骤 {step.step_index}</span>
              <span className="badge bg-neutral-100 text-neutral-600">{step.tool_name}</span>
              <span className={`badge ${meta.className}`}>{meta.label}</span>
              {step.healed ? <span className="badge bg-teal-50 text-teal-700">已自愈</span> : null}
              <span className="ml-auto">
                {pending ? '执行中…' : step.duration_ms > 0 ? `${step.duration_ms} ms` : ''}
              </span>
            </div>
            {step.thought ? <p className="mt-1.5 text-sm text-neutral-600">{step.thought}</p> : null}
            <div className="mt-1.5">
              <StepInput step={step} />
            </div>
            {!pending && step.tool_name !== 'finish' ? (
              <details className="mt-2" open={step.status === 'error'}>
                <summary className="cursor-pointer text-xs text-accent-600 hover:text-accent-700">
                  查看结果
                </summary>
                <div className="mt-2">
                  <StepOutput step={step} />
                </div>
              </details>
            ) : null}
          </div>
        );
      })}
    </div>
  );
}
