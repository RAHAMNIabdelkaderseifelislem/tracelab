/**
 * Storage contract + in-memory implementation.
 *
 * The in-memory store is the default so `npm run dev:api` works with zero
 * infrastructure, and it is the reference implementation every other backend
 * must match.
 */
import type { EvalRun, Score, TraceWithSpans } from '@tracelab/core';
import { sumCost } from '@tracelab/core';

import { nowMs } from './clock.js';

export interface TraceListItem {
  id: string;
  projectId: string;
  name: string;
  timestamp: string;
  sessionId: string | null;
  userId: string | null;
  tags: string[];
  spanCount: number;
  /** Wall-clock duration of the trace in ms. */
  durationMs: number;
  totalCostUsd: number;
  totalTokens: number;
  /** `error` when any span failed or the trace carries an error. */
  status: 'ok' | 'error';
  models: string[];
}

export interface TraceQuery {
  projectId: string;
  /** Case-insensitive substring match on trace name. */
  search?: string;
  tags?: string[];
  status?: 'ok' | 'error';
  /** ISO lower bound on trace timestamp. */
  from?: string;
  /** ISO upper bound on trace timestamp. */
  to?: string;
  limit?: number;
  /** Opaque cursor from a previous page (`timestamp|id`). */
  cursor?: string | null;
}

export interface Page<T> {
  items: T[];
  nextCursor: string | null;
}

export interface ProjectStats {
  projectId: string;
  windowHours: number;
  traceCount: number;
  spanCount: number;
  errorTraceCount: number;
  errorRate: number;
  totalCostUsd: number;
  totalTokens: number;
  p50LatencyMs: number;
  p95LatencyMs: number;
  models: Array<{ model: string; count: number; costUsd: number }>;
  scores: Array<{ name: string; count: number; avg: number }>;
}

export interface Store {
  readonly kind: string;
  init(): Promise<void>;
  close(): Promise<void>;
  upsertTrace(trace: TraceWithSpans): Promise<void>;
  getTrace(projectId: string, id: string): Promise<TraceWithSpans | null>;
  listTraces(query: TraceQuery): Promise<Page<TraceListItem>>;
  addScores(scores: Score[]): Promise<void>;
  listScores(projectId: string, traceId: string): Promise<Score[]>;
  saveEvalRun(run: EvalRun): Promise<void>;
  getEvalRun(projectId: string, id: string): Promise<EvalRun | null>;
  listEvalRuns(projectId: string, limit?: number): Promise<EvalRun[]>;
  stats(projectId: string, windowHours?: number): Promise<ProjectStats>;
}

/** Derive the list-row summary for a trace. */
export function toTraceListItem(trace: TraceWithSpans): TraceListItem {
  const spans = trace.spans;
  const starts = spans.map((s) => Date.parse(s.startTime)).filter(Number.isFinite);
  const ends = spans.map((s) => Date.parse(s.endTime ?? s.startTime)).filter(Number.isFinite);
  const startedAt = Date.parse(trace.timestamp);
  const first = Number.isFinite(startedAt) ? Math.min(startedAt, ...starts) : Math.min(...starts);
  const last = ends.length > 0 ? Math.max(...ends) : first;
  const durationMs = spans.length > 0 && Number.isFinite(first) ? Math.max(0, last - first) : 0;

  const totalTokens = spans.reduce((acc, span) => {
    const usage = span.usage;
    if (!usage) return acc;
    const total = usage.total ?? (usage.input ?? 0) + (usage.output ?? 0);
    return acc + total;
  }, 0);
  const models = [
    ...new Set(
      spans.map((s) => s.model).filter((m): m is string => typeof m === 'string' && m.length > 0),
    ),
  ];
  const hasError = spans.some((s) => s.status === 'error') || Boolean(trace.metadata?.error);

  return {
    id: trace.id,
    projectId: trace.projectId,
    name: trace.name,
    timestamp: trace.timestamp,
    sessionId: trace.sessionId ?? null,
    userId: trace.userId ?? null,
    tags: trace.tags,
    spanCount: spans.length,
    durationMs,
    totalCostUsd: sumCost(spans),
    totalTokens,
    status: hasError ? 'error' : 'ok',
    models,
  };
}

const DEFAULT_LIMIT = 50;
const MAX_LIMIT = 200;

function encodeCursor(trace: { timestamp: string; id: string }): string {
  return Buffer.from(`${trace.timestamp}|${trace.id}`).toString('base64url');
}

function decodeCursor(cursor: string): { timestamp: string; id: string } | null {
  try {
    const [timestamp, id] = Buffer.from(cursor, 'base64url').toString('utf8').split('|');
    if (!timestamp || !id) return null;
    return { timestamp, id };
  } catch {
    return null;
  }
}

export class MemoryStore implements Store {
  readonly kind = 'memory';
  private readonly traces = new Map<string, TraceWithSpans>();
  private readonly scores: Score[] = [];
  private readonly evalRuns = new Map<string, EvalRun>();

  async init(): Promise<void> {
    /* nothing to do */
  }

  async close(): Promise<void> {
    this.traces.clear();
    this.scores.length = 0;
    this.evalRuns.clear();
  }

  async upsertTrace(trace: TraceWithSpans): Promise<void> {
    const existing = this.traces.get(trace.id);
    if (!existing) {
      this.traces.set(trace.id, trace);
      return;
    }
    // Idempotent merge: late-arriving spans extend an existing trace.
    const byId = new Map(existing.spans.map((span) => [span.id, span]));
    for (const span of trace.spans) byId.set(span.id, span);
    this.traces.set(trace.id, {
      ...existing,
      ...trace,
      spans: [...byId.values()],
    });
  }

  async getTrace(projectId: string, id: string): Promise<TraceWithSpans | null> {
    const trace = this.traces.get(id);
    if (!trace || trace.projectId !== projectId) return null;
    return trace;
  }

  async listTraces(query: TraceQuery): Promise<Page<TraceListItem>> {
    const limit = Math.min(Math.max(query.limit ?? DEFAULT_LIMIT, 1), MAX_LIMIT);
    const search = query.search?.toLowerCase();
    const from = query.from ? Date.parse(query.from) : Number.NEGATIVE_INFINITY;
    const to = query.to ? Date.parse(query.to) : Number.POSITIVE_INFINITY;

    let items = [...this.traces.values()]
      .filter((trace) => trace.projectId === query.projectId)
      .map(toTraceListItem)
      .filter((item) => {
        const ts = Date.parse(item.timestamp);
        if (ts < from || ts > to) return false;
        if (search && !item.name.toLowerCase().includes(search) && !item.id.includes(search))
          return false;
        if (query.status && item.status !== query.status) return false;
        if (query.tags && query.tags.length > 0) {
          if (!query.tags.every((tag) => item.tags.includes(tag))) return false;
        }
        return true;
      })
      .sort((a, b) => {
        const delta = Date.parse(b.timestamp) - Date.parse(a.timestamp);
        return delta !== 0 ? delta : a.id.localeCompare(b.id);
      });

    const cursor = query.cursor ? decodeCursor(query.cursor) : null;
    if (cursor) {
      items = items.filter(
        (item) =>
          Date.parse(item.timestamp) < Date.parse(cursor.timestamp) ||
          (item.timestamp === cursor.timestamp && item.id > cursor.id),
      );
    }

    const page = items.slice(0, limit);
    const hasMore = items.length > limit;
    const last = page.at(-1);
    return {
      items: page,
      nextCursor: hasMore && last ? encodeCursor(last) : null,
    };
  }

  async addScores(scores: Score[]): Promise<void> {
    this.scores.push(...scores);
  }

  async listScores(projectId: string, traceId: string): Promise<Score[]> {
    return this.scores
      .filter((score) => score.projectId === projectId && score.traceId === traceId)
      .sort((a, b) => Date.parse(a.createdAt) - Date.parse(b.createdAt));
  }

  async saveEvalRun(run: EvalRun): Promise<void> {
    this.evalRuns.set(run.id, run);
  }

  async getEvalRun(projectId: string, id: string): Promise<EvalRun | null> {
    const run = this.evalRuns.get(id);
    if (!run || run.projectId !== projectId) return null;
    return run;
  }

  async listEvalRuns(projectId: string, limit = 20): Promise<EvalRun[]> {
    return [...this.evalRuns.values()]
      .filter((run) => run.projectId === projectId)
      .sort((a, b) => Date.parse(b.startedAt) - Date.parse(a.startedAt))
      .slice(0, limit);
  }

  async stats(projectId: string, windowHours = 24): Promise<ProjectStats> {
    const since = nowMs() - windowHours * 3_600_000;
    const traces = [...this.traces.values()]
      .filter((trace) => trace.projectId === projectId)
      .filter((trace) => Date.parse(trace.timestamp) >= since)
      .map(toTraceListItem);

    const latencies = traces.map((t) => t.durationMs).sort((a, b) => a - b);
    const modelCounts = new Map<string, { count: number; costUsd: number }>();
    for (const trace of traces) {
      const spans = this.traces.get(trace.id)?.spans ?? [];
      for (const span of spans) {
        if (!span.model) continue;
        const entry = modelCounts.get(span.model) ?? { count: 0, costUsd: 0 };
        entry.count += 1;
        entry.costUsd += span.costUsd ?? 0;
        modelCounts.set(span.model, entry);
      }
    }

    const scoreBuckets = new Map<string, number[]>();
    for (const score of this.scores) {
      if (score.projectId !== projectId) continue;
      if (Date.parse(score.createdAt) < since) continue;
      const list = scoreBuckets.get(score.name) ?? [];
      list.push(score.value);
      scoreBuckets.set(score.name, list);
    }

    const errorTraceCount = traces.filter((t) => t.status === 'error').length;
    return {
      projectId,
      windowHours,
      traceCount: traces.length,
      spanCount: traces.reduce((acc, t) => acc + t.spanCount, 0),
      errorTraceCount,
      errorRate: traces.length === 0 ? 0 : errorTraceCount / traces.length,
      totalCostUsd: Math.round(traces.reduce((acc, t) => acc + t.totalCostUsd, 0) * 1e8) / 1e8,
      totalTokens: traces.reduce((acc, t) => acc + t.totalTokens, 0),
      p50LatencyMs: percentile(latencies, 50),
      p95LatencyMs: percentile(latencies, 95),
      models: [...modelCounts.entries()]
        .map(([model, value]) => ({ model, count: value.count, costUsd: value.costUsd }))
        .sort((a, b) => b.count - a.count),
      scores: [...scoreBuckets.entries()]
        .map(([name, values]) => ({
          name,
          count: values.length,
          avg: values.reduce((acc, v) => acc + v, 0) / values.length,
        }))
        .sort((a, b) => b.count - a.count),
    };
  }
}

function percentile(sorted: number[], p: number): number {
  if (sorted.length === 0) return 0;
  const rank = (Math.min(100, Math.max(0, p)) / 100) * (sorted.length - 1);
  const lower = Math.floor(rank);
  const upper = Math.ceil(rank);
  const lo = sorted[lower] as number;
  const hi = sorted[upper] as number;
  return Math.round(lo + (hi - lo) * (rank - lower));
}
