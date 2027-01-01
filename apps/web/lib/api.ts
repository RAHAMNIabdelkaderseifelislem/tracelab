/**
 * Read-only API client for the dashboard.
 *
 * Every call degrades to the demo dataset instead of throwing: a dashboard
 * that renders sample data with a clear "demo" banner is better than an error
 * page, and far better than an empty one.
 */
import {
  demoScores,
  demoStats,
  demoTraceDetail,
  demoTraceDetailError,
  demoTraceList,
} from './demo';
import type { HumanLabel } from './eval-types';
import type {
  ArchitectureReport,
  ProjectStats,
  RunCaseItem,
  RunDetail,
  RunDiagnosis,
  Score,
  TraceDetail,
  TraceListItem,
} from './types';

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

export interface TraceQuery {
  search?: string;
  status?: 'ok' | 'error';
  tags?: string;
}

export async function getTraces(filters: TraceQuery = {}): Promise<FetchResult<TraceListItem[]>> {
  const { search, status, tags } = filters;
  const query = new URLSearchParams({ projectId: PROJECT_ID, limit: '50' });
  if (search) query.set('search', search);
  if (status) query.set('status', status);
  if (tags) query.set('tags', tags);
  const data = await request<{ items: TraceListItem[] }>(`/v1/traces?${query.toString()}`);
  if (!data) {
    let filtered = search
      ? demoTraceList.filter((trace) => trace.name.toLowerCase().includes(search.toLowerCase()))
      : demoTraceList;
    if (status) filtered = filtered.filter((trace) => trace.status === status);
    if (tags) {
      const wanted = tags
        .split(',')
        .map((tag) => tag.trim())
        .filter(Boolean);
      filtered = filtered.filter((trace) => wanted.every((tag) => trace.tags.includes(tag)));
    }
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

export async function getMetricKinds(): Promise<Map<string, string> | null> {
  const data = await request<{ items: Array<{ id: string; kind: string }> }>('/v1/metrics');
  if (!data) return null;
  return new Map(data.items.map((item) => [item.id, item.kind]));
}

/**
 * Run reads (detail, cases, architecture). Unlike the trace reads above these
 * have no demo fallback: a run is a record of evidence, and inventing one —
 * above all an architecture graph — would be showing the user a finding nobody
 * made. Demo mode and API failures both surface as `null`, and the pages say
 * so plainly.
 */
export async function getRun(id: string): Promise<RunDetail | null> {
  return request<RunDetail>(
    `/v1/runs/${encodeURIComponent(id)}?projectId=${encodeURIComponent(PROJECT_ID)}`,
  );
}

export async function getRunCases(id: string): Promise<RunCaseItem[]> {
  const data = await request<{ items: RunCaseItem[] }>(
    `/v1/runs/${encodeURIComponent(id)}/cases?projectId=${encodeURIComponent(PROJECT_ID)}&limit=200`,
  );
  return data?.items ?? [];
}

/** Human labels recorded against a run (initial queue state, #9). */
export async function getRunLabels(id: string): Promise<HumanLabel[]> {
  const data = await request<{ items: HumanLabel[] }>(
    `/v1/runs/${encodeURIComponent(id)}/labels?projectId=${encodeURIComponent(PROJECT_ID)}`,
  );
  return data?.items ?? [];
}

export async function getRunDiagnosis(id: string): Promise<RunDiagnosis | null> {
  return request<RunDiagnosis>(
    `/v1/runs/${encodeURIComponent(id)}/diagnosis?projectId=${encodeURIComponent(PROJECT_ID)}`,
  );
}

export async function getRunArchitecture(
  id: string,
): Promise<FetchResult<ArchitectureReport | null>> {
  const data = await request<ArchitectureReport>(
    `/v1/runs/${encodeURIComponent(id)}/architecture?projectId=${encodeURIComponent(PROJECT_ID)}&history=10`,
  );
  return { data, demo: false };
}

export async function getRuns(limit = 20): Promise<FetchResult<RunDetail[]>> {
  const data = await request<{ items: RunDetail[] }>(
    `/v1/runs?projectId=${encodeURIComponent(PROJECT_ID)}&limit=${limit}`,
  );
  return data ? { data: data.items, demo: false } : { data: [], demo: true };
}
