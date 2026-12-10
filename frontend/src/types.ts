export interface User {
  id: number;
  email: string;
  created_at: string;
}

export interface DatasetColumn {
  name: string;
  dtype: string;
  sample: string[];
}

export interface Dataset {
  id: number;
  name: string;
  original_filename: string;
  row_count: number;
  column_count: number;
  columns: DatasetColumn[];
  created_at: string;
}

export interface PreviewColumn {
  name: string;
  dtype: string;
}

export interface PreviewData {
  columns: PreviewColumn[];
  rows: (string | number | null)[][];
  total: number;
}

export interface SessionItem {
  id: number;
  dataset_id: number;
  title: string;
  last_question: string;
  last_status: string;
  created_at?: string;
  updated_at: string;
}

export interface RunSummary {
  id: number;
  question: string;
  status: RunStatus;
  answer: string | null;
  step_count: number;
  latency_ms: number;
  created_at: string;
}

export interface SessionDetail {
  id: number;
  dataset_id: number;
  title: string;
  created_at: string;
  updated_at: string;
  runs: RunSummary[];
}

export type RunStatus = 'pending' | 'running' | 'waiting_confirm' | 'done' | 'failed' | 'cancelled';
export type StepStatus = 'success' | 'error' | 'skipped';

export interface RunStep {
  id: number;
  step_index: number;
  thought: string;
  tool_name: string;
  tool_input: Record<string, unknown>;
  tool_output: string;
  status: StepStatus;
  error?: string | null;
  duration_ms: number;
  healed: boolean;
  created_at?: string;
  pending?: boolean;
}

export interface Artifact {
  id: number;
  type: 'chart' | 'file' | string;
  title: string;
  content: Record<string, unknown>;
  created_at?: string;
}

export interface Usage {
  prompt_tokens: number;
  completion_tokens: number;
}

export interface RunDetail {
  id: number;
  session_id: number;
  dataset_id: number;
  question: string;
  status: RunStatus;
  plan: string[];
  answer: string | null;
  key_points: string[];
  steps: RunStep[];
  artifacts: Artifact[];
  step_count: number;
  usage: Usage;
  latency_ms: number;
  error: string | null;
  created_at: string;
}

export interface EvalCase {
  id: number;
  question: string;
  expected_keywords: string;
  expected_chart: boolean;
  difficulty: string;
}

export interface EvalMetrics {
  success_rate: number;
  avg_steps: number;
  sql_error_rate: number;
  heal_rate: number;
  chart_rate: number;
  avg_latency_ms: number;
  p95_latency_ms: number;
  avg_tokens: number;
}

export interface EvalConfigSummary {
  index: number;
  label: string;
  config: Record<string, boolean>;
  metrics: EvalMetrics;
}

export interface EvalResultRow {
  id: number;
  case_id: number;
  agent_run_id: number | null;
  question: string;
  expected_keywords: string;
  expected_chart: boolean;
  difficulty: string;
  config_index: number;
  success: boolean;
  steps: number;
  sql_error: boolean;
  healed: boolean;
  latency_ms: number;
  tokens: number;
  hit_rate: number;
  has_chart: boolean;
  answer: string;
  failure_reason: string;
}

export interface EvalRunDetail {
  id: number;
  dataset_id: number;
  status: 'running' | 'done' | 'failed';
  created_at: string;
  progress: { done?: number; total?: number };
  configs: EvalConfigSummary[];
  results: EvalResultRow[];
  error?: string | null;
}

export interface EvalRunListItem {
  id: number;
  status: string;
  created_at: string;
  progress: { done?: number; total?: number };
  configs: EvalConfigSummary[];
}

export interface ChartPayload {
  title: string;
  option: Record<string, unknown>;
}
