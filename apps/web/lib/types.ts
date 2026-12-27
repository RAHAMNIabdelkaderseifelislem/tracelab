/**
 * Dashboard-side view types.
 *
 * These mirror the API responses. They are declared locally rather than
 * imported from `@tracelab/core` so the dashboard can be deployed standalone
 * without transpiling workspace sources.
 */

export interface TraceListItem {
  id: string;
  projectId: string;
  name: string;
  timestamp: string;
  sessionId: string | null;
  userId: string | null;
  tags: string[];
  spanCount: number;
  durationMs: number;
  totalCostUsd: number;
  totalTokens: number;
  status: 'ok' | 'error';
  models: string[];
}

export interface Span {
  id: string;
  traceId: string;
  parentId?: string | null;
  name: string;
  type: 'llm' | 'tool' | 'retriever' | 'agent' | 'chain' | 'embedding' | 'event';
  startTime: string;
  endTime?: string | null;
  durationMs?: number | null;
  status: 'ok' | 'error' | 'unset';
  level?: number;
  model?: string | null;
  provider?: string | null;
  input?: unknown;
  output?: unknown;
  usage?: { input?: number; output?: number; total?: number };
  costUsd?: number | null;
  attributes?: Record<string, unknown>;
  error?: { type?: string; message: string } | null;
}

export interface TraceDetail {
  id: string;
  projectId: string;
  name: string;
  timestamp: string;
  sessionId?: string | null;
  userId?: string | null;
  tags: string[];
  metadata?: Record<string, unknown>;
  input?: unknown;
  output?: unknown;
  environment?: string | null;
  release?: string | null;
  spans: Span[];
}

export interface Score {
  id: string;
  traceId: string;
  spanId?: string | null;
  name: string;
  value: number;
  dataType: 'numeric' | 'boolean' | 'categorical';
  comment?: string | null;
  source: 'api' | 'evaluator' | 'human';
  createdAt: string;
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

export interface EvalRunSummaryItem {
  id: string;
  name: string;
  status: 'running' | 'completed' | 'failed';
  startedAt: string;
  finishedAt: string | null;
  summary: {
    total: number;
    passed: number;
    failed: number;
    passRate: number;
    avgScore: number;
    totalCostUsd: number;
    p50LatencyMs: number;
    p95LatencyMs: number;
  };
}
