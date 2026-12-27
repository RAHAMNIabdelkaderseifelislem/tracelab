/**
 * TraceLab core domain types.
 *
 * Design rule: everything here must be JSON-serialisable. No classes, no
 * functions, no `Date` instances — timestamps are ISO-8601 strings so that a
 * payload produced in Node, Deno, Bun or a browser is byte-identical.
 */

/** Kinds of work a span can represent. */
export type SpanType = 'llm' | 'tool' | 'retriever' | 'agent' | 'chain' | 'embedding' | 'event';

/** Outcome of a span or eval case. */
export type SpanStatus = 'ok' | 'error' | 'unset';

/** Where a score came from. */
export type ScoreSource = 'api' | 'evaluator' | 'human';

/** Shape of a score value, so the UI knows how to render it. */
export type ScoreDataType = 'numeric' | 'boolean' | 'categorical';

export interface TokenUsage {
  input?: number;
  output?: number;
  cacheRead?: number;
  cacheWrite?: number;
  total?: number;
}

export interface SpanError {
  type?: string;
  message: string;
  stack?: string;
}

/**
 * A unit of work inside a trace: one model call, one tool call, one retrieval.
 */
export interface TraceSpan {
  /** Unique span identifier, prefixed `spn_`. */
  id: string;
  /** Trace this span belongs to. */
  traceId: string;
  /** Parent span, or null for the root span. */
  parentId?: string | null;
  /** Human readable operation name, e.g. `retrieve-context`. */
  name: string;
  type: SpanType;
  /** ISO-8601 timestamp. */
  startTime: string;
  /** ISO-8601 timestamp, null while the span is still open. */
  endTime?: string | null;
  durationMs?: number | null;
  status: SpanStatus;
  /** Nesting depth inside the trace, root = 0. */
  level?: number;
  /** Model identifier for `llm` / `embedding` spans. */
  model?: string | null;
  /** Provider that served the model, e.g. `openai`, `anthropic`. */
  provider?: string | null;
  input?: unknown;
  output?: unknown;
  usage?: TokenUsage;
  /** Computed from the pricing table when not supplied by the SDK. */
  costUsd?: number | null;
  attributes?: Record<string, unknown>;
  error?: SpanError | null;
}

/**
 * A trace is one end-to-end request through your LLM application. It is the
 * unit users search, filter and attach scores to.
 */
export interface Trace {
  /** Unique trace identifier, prefixed `trc_`. */
  id: string;
  /** Tenant / environment bucket, e.g. `prod`, `staging`. */
  projectId: string;
  name: string;
  /** Groups sibling requests, e.g. a chat thread id. */
  sessionId?: string | null;
  /** End-user identifier. Hash it if it is personal data. */
  userId?: string | null;
  /** ISO-8601 timestamp of the first span. */
  timestamp: string;
  tags: string[];
  metadata?: Record<string, unknown>;
  input?: unknown;
  output?: unknown;
  release?: string | null;
  environment?: string | null;
  bookmarked?: boolean;
}

/** A trace plus the spans that compose it. */
export interface TraceWithSpans extends Trace {
  spans: TraceSpan[];
}

/**
 * A measurement attached to a trace or span. TraceLab normalises numeric
 * scores to `0..1`; higher is always better.
 */
export interface Score {
  id: string;
  projectId: string;
  traceId: string;
  spanId?: string | null;
  /** Evaluator or metric name, e.g. `answer-correctness`. */
  name: string;
  /** Numeric value in `0..1`; booleans are stored as 1 or 0. */
  value: number;
  dataType: ScoreDataType;
  comment?: string | null;
  source: ScoreSource;
  /** Identifier of the evaluator that produced the score, if any. */
  evaluatorId?: string | null;
  /** ISO-8601 timestamp. */
  createdAt: string;
}

/** One row of an evaluation dataset. */
export interface DatasetItem {
  id: string;
  datasetId: string;
  input: unknown;
  expected?: unknown;
  metadata?: Record<string, unknown>;
}

export interface Dataset {
  id: string;
  projectId: string;
  name: string;
  description?: string | null;
  createdAt: string;
  itemCount?: number;
}

/** Result of scoring a single dataset item during an eval run. */
export interface EvalCaseResult {
  caseId: string;
  input: unknown;
  expected?: unknown;
  output: unknown;
  /** Per-evaluator outcomes for this case. */
  scores: EvalCaseScore[];
  /** True when every evaluator's `passed` is true. */
  passed: boolean;
  latencyMs: number;
  costUsd: number;
  error?: string | null;
}

export interface EvalCaseScore {
  evaluatorId: string;
  name: string;
  value: number;
  passed: boolean;
  reason?: string | null;
}

export type EvalRunStatus = 'running' | 'completed' | 'failed';

/** Aggregate statistics for an eval run. */
export interface EvalSummary {
  total: number;
  passed: number;
  failed: number;
  /** `passed / total`, or 0 when there are no cases. */
  passRate: number;
  /** Mean of all per-case mean scores. */
  avgScore: number;
  totalCostUsd: number;
  /** Median per-case latency. */
  p50LatencyMs: number;
  /** 95th percentile per-case latency. */
  p95LatencyMs: number;
}

export interface EvalRun {
  id: string;
  projectId: string;
  name: string;
  datasetId: string;
  status: EvalRunStatus;
  startedAt: string;
  finishedAt?: string | null;
  /** Pass/fail threshold applied to each case's mean score. */
  passThreshold: number;
  results: EvalCaseResult[];
  summary: EvalSummary;
  /** Free-form git SHA, model name, prompt version, etc. */
  metadata?: Record<string, unknown>;
}

/** Result of comparing an eval run against a baseline. */
export interface RegressionReport {
  /** True when the run is not worse than baseline beyond tolerance. */
  ok: boolean;
  baselinePassRate: number;
  currentPassRate: number;
  passRateDelta: number;
  baselineAvgScore: number;
  currentAvgScore: number;
  scoreDelta: number;
  /** Cases that passed in the baseline and fail now. */
  regressedCases: string[];
  /** Cases that failed in the baseline and pass now. */
  fixedCases: string[];
  /** Names of evaluators whose mean score dropped beyond tolerance. */
  regressedEvaluators: string[];
}
