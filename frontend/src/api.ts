import type {
  Dataset,
  EvalCase,
  EvalRunDetail,
  EvalRunListItem,
  PreviewData,
  RunDetail,
  SessionDetail,
  SessionItem,
  User,
} from './types';

const API_BASE = (import.meta.env.VITE_API_BASE as string | undefined) ?? '/api/v1';
const TOKEN_KEY = 'data-agent-token';

export class ApiError extends Error {
  code: number;

  constructor(message: string, code = 0) {
    super(message);
    this.code = code;
  }
}

export function getToken(): string | null {
  return localStorage.getItem(TOKEN_KEY);
}

export function setToken(token: string | null): void {
  if (token) {
    localStorage.setItem(TOKEN_KEY, token);
  } else {
    localStorage.removeItem(TOKEN_KEY);
  }
}

function authHeaders(): Record<string, string> {
  const token = getToken();
  return token ? { Authorization: `Bearer ${token}` } : {};
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers);
  if (!(init.body instanceof FormData)) {
    headers.set('Content-Type', 'application/json');
  }
  const token = getToken();
  if (token) {
    headers.set('Authorization', `Bearer ${token}`);
  }
  const response = await fetch(`${API_BASE}${path}`, { ...init, headers });
  if (response.status === 401 && token) {
    setToken(null);
    window.location.href = '/login';
    throw new ApiError('登录已过期', 401);
  }
  const text = await response.text();
  let body: { code?: number; message?: string; data?: unknown } | null = null;
  try {
    body = text ? JSON.parse(text) : null;
  } catch {
    body = null;
  }
  if (!response.ok || !body || body.code !== 0) {
    throw new ApiError(body?.message || `请求失败（HTTP ${response.status}）`, body?.code ?? response.status);
  }
  return body.data as T;
}

export const api = {
  // 鉴权
  register(email: string, password: string) {
    return request<{ id: number; email: string }>('/auth/register', {
      method: 'POST',
      body: JSON.stringify({ email, password }),
    });
  },
  async login(email: string, password: string) {
    const data = await request<{ access_token: string; token_type: string }>('/auth/login', {
      method: 'POST',
      body: JSON.stringify({ email, password }),
    });
    setToken(data.access_token);
    return data;
  },
  me() {
    return request<User>('/auth/me');
  },
  logout() {
    setToken(null);
  },

  // 数据集
  listDatasets() {
    return request<Dataset[]>('/datasets');
  },
  getDataset(id: number) {
    return request<Dataset>(`/datasets/${id}`);
  },
  previewDataset(id: number, limit = 100) {
    return request<PreviewData>(`/datasets/${id}/preview?limit=${limit}`);
  },
  uploadDataset(file: File, name: string) {
    const form = new FormData();
    form.append('file', file);
    form.append('name', name);
    return request<Dataset>('/datasets', { method: 'POST', body: form });
  },
  deleteDataset(id: number) {
    return request<{ deleted: boolean }>(`/datasets/${id}`, { method: 'DELETE' });
  },

  // 分析
  startRun(payload: {
    dataset_id: number;
    session_id?: number;
    question: string;
    require_confirm?: boolean;
  }) {
    return request<{ run_id: number; session_id: number }>('/analysis/run', {
      method: 'POST',
      body: JSON.stringify(payload),
    });
  },
  getRun(runId: number) {
    return request<RunDetail>(`/analysis/runs/${runId}`);
  },
  confirmRun(runId: number, approve: boolean, feedback?: string) {
    return request<{ approved: boolean }>(`/analysis/runs/${runId}/confirm`, {
      method: 'POST',
      body: JSON.stringify({ approve, feedback: feedback ?? '' }),
    });
  },
  cancelRun(runId: number) {
    return request<{ cancelled: boolean; status: string }>(`/analysis/runs/${runId}/cancel`, {
      method: 'POST',
    });
  },

  // 会话
  listSessions(datasetId: number) {
    return request<SessionItem[]>(`/sessions?dataset_id=${datasetId}`);
  },
  getSession(sessionId: number) {
    return request<SessionDetail>(`/sessions/${sessionId}`);
  },
  deleteSession(sessionId: number) {
    return request<{ deleted: boolean }>(`/sessions/${sessionId}`, { method: 'DELETE' });
  },

  // 评测
  listEvalCases(datasetId: number) {
    return request<EvalCase[]>(`/eval/cases?dataset_id=${datasetId}`);
  },
  importEvalCases(datasetId: number, file: File) {
    const form = new FormData();
    form.append('dataset_id', String(datasetId));
    form.append('file', file);
    return request<{ imported: number }>('/eval/cases/import', { method: 'POST', body: form });
  },
  startEval(datasetId: number) {
    return request<{ eval_run_id: number; case_count: number; config_count: number }>('/eval/run', {
      method: 'POST',
      body: JSON.stringify({ dataset_id: datasetId }),
    });
  },
  listEvalRuns(datasetId: number) {
    return request<EvalRunListItem[]>(`/eval/runs?dataset_id=${datasetId}`);
  },
  getEvalRun(evalRunId: number) {
    return request<EvalRunDetail>(`/eval/runs/${evalRunId}`);
  },
  async exportEvalReport(evalRunId: number): Promise<void> {
    const response = await fetch(`${API_BASE}/eval/runs/${evalRunId}/export`, {
      headers: authHeaders(),
    });
    if (!response.ok) {
      const text = await response.text();
      throw new ApiError(text || '导出失败', response.status);
    }
    const blob = await response.blob();
    const url = URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.href = url;
    link.download = `eval-report-${evalRunId}.md`;
    document.body.appendChild(link);
    link.click();
    link.remove();
    URL.revokeObjectURL(url);
  },
};

export interface StreamHandlers {
  onEvent: (event: string, data: any) => void;
  onDone: () => void;
  onError: (error: Error) => void;
}

/**
 * 用 fetch 读取 SSE（支持 Authorization 头），返回中止函数。
 */
export function streamRun(runId: number, handlers: StreamHandlers): () => void {
  const controller = new AbortController();
  const run = async () => {
    try {
      const response = await fetch(`${API_BASE}/analysis/runs/${runId}/stream`, {
        headers: authHeaders(),
        signal: controller.signal,
      });
      if (!response.ok || !response.body) {
        throw new Error(`事件流连接失败（HTTP ${response.status}）`);
      }
      const reader = response.body.getReader();
      const decoder = new TextDecoder('utf-8');
      let buffer = '';
      let finished = false;
      while (!finished) {
        const { value, done } = await reader.read();
        if (done) {
          break;
        }
        buffer += decoder.decode(value, { stream: true });
        let index = buffer.indexOf('\n\n');
        while (index >= 0) {
          const chunk = buffer.slice(0, index);
          buffer = buffer.slice(index + 2);
          let eventName = 'message';
          const dataLines: string[] = [];
          for (const line of chunk.split('\n')) {
            if (line.startsWith('event:')) {
              eventName = line.slice(6).trim();
            } else if (line.startsWith('data:')) {
              dataLines.push(line.slice(5).trim());
            }
          }
          if (dataLines.length > 0) {
            let data: any = dataLines.join('\n');
            try {
              data = JSON.parse(data);
            } catch {
              // 保留原始文本
            }
            handlers.onEvent(eventName, data);
            if (['final', 'error', 'run_cancelled'].includes(eventName)) {
              finished = true;
              break;
            }
          }
          index = buffer.indexOf('\n\n');
        }
      }
      handlers.onDone();
    } catch (error) {
      if ((error as Error).name !== 'AbortError') {
        handlers.onError(error as Error);
      }
    }
  };
  void run();
  return () => controller.abort();
}
