/**
 * Read-only API client for the dashboard.
 *
 * Every call degrades to the demo dataset instead of throwing: a dashboard
 * that renders sample data with a clear "demo" banner is better than an error
 * page, and far better than an empty one.
 */
import {
  demoEvalRuns,
  demoScores,
  demoStats,
  demoTraceDetail,
  demoTraceDetailError,
  demoTraceList,
} from './demo';
import type { EvalRunSummaryItem, ProjectStats, Score, TraceDetail, TraceListItem } from './types';

const API_URL = (
  process.env.TRACELAB_API_URL ??
  process.env.NEXT_PUBLIC_TRACELAB_API_URL ??
  ''
).replace(/\/+$/, '');
const PROJECT_ID = process.env.TRACELAB_PROJECT_ID ?? 'demo';
const API_KEY = process.env.TRACELAB_API_KEY ?? '';

export const apiConfigured = API_URL.length > 0;

interface FetchResult<T> {
  data: T;
  demo: boolean;
}

async function request<T>(path: string): Promise<T | null> {
  if (!apiConfigured) return null;
  try {
    const headers: Record<string, string> = { accept: 'application/json' };
    if (API_KEY) headers.authorization = `Bearer ${API_KEY}`;
    const res = await fetch(`${API_URL}${path}`, {
      headers,
      cache: 'no-store',
      signal: AbortSignal.timeout(4_000),
    });
    if (!res.ok) return null;
    return (await res.json()) as T;
  } catch {
    return null;
  }
}

export async function getStats(windowHours = 24): Promise<FetchResult<ProjectStats>> {
  const data = await request<ProjectStats>(
    `/v1/stats?projectId=${encodeURIComponent(PROJECT_ID)}&windowHours=${windowHours}`,
  );
  return data ? { data, demo: false } : { data: demoStats, demo: true };
}

export async function getTraces(search?: string): Promise<FetchResult<TraceListItem[]>> {
  const query = new URLSearchParams({ projectId: PROJECT_ID, limit: '50' });
  if (search) query.set('search', search);
  const data = await request<{ items: TraceListItem[] }>(`/v1/traces?${query.toString()}`);
  if (!data) {
    const filtered = search
      ? demoTraceList.filter((trace) => trace.name.toLowerCase().includes(search.toLowerCase()))
      : demoTraceList;
    return { data: filtered, demo: true };
  }
  return { data: data.items, demo: false };
}

export async function getTrace(
  id: string,
): Promise<FetchResult<{ trace: TraceDetail; scores: Score[] } | null>> {
  const data = await request<{ trace: TraceDetail; scores: Score[] }>(
    `/v1/traces/${encodeURIComponent(id)}?projectId=${encodeURIComponent(PROJECT_ID)}`,
  );
  if (data) return { data, demo: false };

  if (id === demoTraceDetail.id)
    return { data: { trace: demoTraceDetail, scores: demoScores }, demo: true };
  if (id === demoTraceDetailError.id) {
    return { data: { trace: demoTraceDetailError, scores: [] }, demo: true };
  }
  return { data: null, demo: true };
}

export async function getEvalRuns(): Promise<FetchResult<EvalRunSummaryItem[]>> {
  const data = await request<{ items: EvalRunSummaryItem[] }>(
    `/v1/eval-runs?projectId=${encodeURIComponent(PROJECT_ID)}&limit=20`,
  );
  return data ? { data: data.items, demo: false } : { data: demoEvalRuns, demo: true };
}
