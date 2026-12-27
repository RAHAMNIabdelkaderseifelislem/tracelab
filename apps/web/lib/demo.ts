/**
 * Demo dataset.
 *
 * The dashboard must render something useful before a backend exists — for
 * first-run evaluation, for screenshots, and for the hosted preview. When the
 * API is reachable, real data always wins.
 */
import type {
  EvalRunSummaryItem,
  ProjectStats,
  Score,
  Span,
  TraceDetail,
  TraceListItem,
} from './types';

/**
 * Anchored to render time, not a fixed date: the demo must never show
 * "316d ago" on a dashboard that is meant to look like a live project.
 */
const BASE = Date.now() - 60_000;
const minutesAgo = (m: number): string => new Date(BASE - m * 60_000).toISOString();

function span(
  id: string,
  name: string,
  type: Span['type'],
  offsetMs: number,
  durationMs: number,
  extra: Partial<Span> = {},
): Span {
  const start = BASE - 600_000 + offsetMs;
  return {
    id,
    traceId: 'trc_demo1',
    name,
    type,
    startTime: new Date(start).toISOString(),
    endTime: new Date(start + durationMs).toISOString(),
    durationMs,
    status: 'ok',
    ...extra,
  };
}

export const demoTraceDetail: TraceDetail = {
  id: 'trc_demo1',
  projectId: 'demo',
  name: 'support-agent / refund-question',
  timestamp: minutesAgo(60),
  sessionId: 'sess_9f2a',
  userId: 'user_1042',
  tags: ['prod', 'support'],
  environment: 'production',
  release: 'a41f9c2',
  input: {
    question: 'I was charged twice for order #8812. Can I get a refund?',
    locale: 'en-GB',
  },
  output:
    'I can see two charges of £42.00 on order #8812. I have opened refund request RF-3310 for the duplicate; it will land in 3-5 working days.',
  metadata: { channel: 'web-chat', plan: 'growth' },
  spans: [
    span('spn_demo1', 'classify-intent', 'chain', 0, 240, { level: 1 }),
    span('spn_demo2', 'retrieve-policy', 'retriever', 250, 310, {
      level: 2,
      attributes: { documents: 4, index: 'support-kb-v7' },
      output: ['refund-policy#duplicate-charges', 'billing-faq#timelines'],
    }),
    span('spn_demo3', 'lookup-order', 'tool', 570, 180, {
      level: 2,
      attributes: { tool: 'orders.get', orderId: '8812' },
      output: { charges: 2, amountGbp: 42 },
    }),
    span('spn_demo4', 'draft-answer', 'llm', 760, 1240, {
      level: 2,
      model: 'gpt-4o-mini',
      provider: 'openai',
      usage: { input: 1840, output: 210, total: 2050 },
      costUsd: 0.000402,
      attributes: { temperature: 0.2, promptVersion: 'refund-v3' },
    }),
    span('spn_demo5', 'open-refund', 'tool', 2020, 260, {
      level: 2,
      attributes: { tool: 'refunds.create', requestId: 'RF-3310' },
    }),
  ],
};

const failed: Span = {
  ...span('spn_demo6', 'draft-answer', 'llm', 300, 2600, {
    level: 2,
    model: 'gpt-4o',
    provider: 'openai',
    usage: { input: 2240, output: 0, total: 2240 },
    costUsd: 0.0056,
  }),
  status: 'error',
  error: { type: 'RateLimitError', message: '429 rate limit exceeded after 2 retries' },
  traceId: 'trc_demo2',
};

export const demoTraceDetailError: TraceDetail = {
  id: 'trc_demo2',
  projectId: 'demo',
  name: 'support-agent / escalation',
  timestamp: minutesAgo(18),
  sessionId: 'sess_be71',
  userId: 'user_2277',
  tags: ['prod', 'support', 'escalation'],
  environment: 'production',
  release: 'a41f9c2',
  input: { question: 'This is the third time I am asking about my invoice.' },
  output: null,
  metadata: { channel: 'email', error: 'RateLimitError' },
  spans: [
    span('spn_demo7', 'classify-intent', 'chain', 0, 210, { level: 1, traceId: 'trc_demo2' }),
    failed,
  ],
};

const rows: Array<[string, string, number, number, number, number, 'ok' | 'error', string[]]> = [
  ['trc_demo1', 'support-agent / refund-question', 60, 2280, 5, 0.000891, 'ok', ['gpt-4o-mini']],
  ['trc_demo2', 'support-agent / escalation', 18, 2810, 2, 0.0056, 'error', ['gpt-4o']],
  ['trc_demo3', 'doc-qa / api-reference', 96, 1420, 3, 0.000311, 'ok', ['gpt-4o-mini']],
  ['trc_demo4', 'summarise-thread / weekly', 132, 5210, 6, 0.0124, 'ok', ['gpt-4o']],
  ['trc_demo5', 'doc-qa / onboarding', 187, 990, 3, 0.000204, 'ok', ['gpt-4o-mini']],
  ['trc_demo6', 'support-agent / billing', 240, 1750, 4, 0.000742, 'ok', ['gpt-4o-mini']],
  ['trc_demo7', 'intent-router / triage', 305, 640, 2, 0.000098, 'ok', ['gpt-4o-mini']],
  ['trc_demo8', 'doc-qa / pricing', 372, 1180, 3, 0.000266, 'ok', ['claude-sonnet-4']],
];

export const demoTraceList: TraceListItem[] = rows.map(
  ([id, name, minutes, durationMs, spanCount, totalCostUsd, status, models]) => ({
    id,
    projectId: 'demo',
    name,
    timestamp: minutesAgo(minutes),
    sessionId: `sess_${id.slice(-3)}`,
    userId: 'user_1042',
    tags: status === 'error' ? ['prod', 'escalation'] : ['prod'],
    spanCount,
    durationMs,
    totalCostUsd,
    totalTokens: spanCount * 640,
    status,
    models,
  }),
);

export const demoStats: ProjectStats = {
  projectId: 'demo',
  windowHours: 24,
  traceCount: 1_284,
  spanCount: 6_912,
  errorTraceCount: 27,
  errorRate: 27 / 1284,
  totalCostUsd: 4.8123,
  totalTokens: 2_918_440,
  p50LatencyMs: 1_460,
  p95LatencyMs: 5_380,
  models: [
    { model: 'gpt-4o-mini', count: 4_820, costUsd: 1.204 },
    { model: 'gpt-4o', count: 1_540, costUsd: 3.318 },
    { model: 'claude-sonnet-4', count: 402, costUsd: 0.284 },
    { model: 'text-embedding-3-small', count: 150, costUsd: 0.006 },
  ],
  scores: [
    { name: 'answer-correctness', count: 980, avg: 0.86 },
    { name: 'groundedness', count: 980, avg: 0.79 },
    { name: 'tone', count: 640, avg: 0.92 },
    { name: 'cost-budget', count: 1_284, avg: 0.97 },
  ],
};

export const demoEvalRuns: EvalRunSummaryItem[] = [
  {
    id: 'evr_demo3',
    name: 'support-agent regression',
    status: 'completed',
    startedAt: minutesAgo(34),
    finishedAt: minutesAgo(31),
    summary: {
      total: 64,
      passed: 61,
      failed: 3,
      passRate: 0.953,
      avgScore: 0.914,
      totalCostUsd: 0.4821,
      p50LatencyMs: 1_820,
      p95LatencyMs: 4_910,
    },
  },
  {
    id: 'evr_demo2',
    name: 'support-agent regression',
    status: 'completed',
    startedAt: minutesAgo(1_460),
    finishedAt: minutesAgo(1_455),
    summary: {
      total: 64,
      passed: 62,
      failed: 2,
      passRate: 0.969,
      avgScore: 0.928,
      totalCostUsd: 0.4677,
      p50LatencyMs: 1_740,
      p95LatencyMs: 4_620,
    },
  },
  {
    id: 'evr_demo1',
    name: 'doc-qa nightly',
    status: 'completed',
    startedAt: minutesAgo(2_880),
    finishedAt: minutesAgo(2_874),
    summary: {
      total: 120,
      passed: 118,
      failed: 2,
      passRate: 0.983,
      avgScore: 0.951,
      totalCostUsd: 0.9104,
      p50LatencyMs: 1_210,
      p95LatencyMs: 3_080,
    },
  },
];

export const demoScores: Score[] = [
  {
    id: 'scr_demo1',
    traceId: 'trc_demo1',
    spanId: null,
    name: 'answer-correctness',
    value: 1,
    dataType: 'numeric',
    comment: 'Refund correctly identified and filed.',
    source: 'evaluator',
    createdAt: minutesAgo(59),
  },
  {
    id: 'scr_demo2',
    traceId: 'trc_demo1',
    spanId: null,
    name: 'groundedness',
    value: 0.88,
    dataType: 'numeric',
    comment: 'All claims supported by retrieved policy documents.',
    source: 'evaluator',
    createdAt: minutesAgo(59),
  },
  {
    id: 'scr_demo3',
    traceId: 'trc_demo1',
    spanId: null,
    name: 'tone',
    value: 0.95,
    dataType: 'numeric',
    comment: 'Empathetic, no over-promising.',
    source: 'human',
    createdAt: minutesAgo(45),
  },
];
