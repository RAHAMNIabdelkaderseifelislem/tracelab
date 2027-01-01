/**
 * Types for the evaluation wizard, mirroring the v0.3.0 API.
 *
 * Declared locally like `types.ts`, so the dashboard stays deployable without
 * transpiling workspace sources. Where the API can send `null` the type says
 * `null`: a score that could not be measured is not a zero, and the dashboard must
 * not be able to pretend otherwise.
 */

export interface MetricSpec {
  id: string;
  version: string;
  summary: string;
  kind: 'deterministic' | 'model_graded';
  requiresExpected: boolean;
  requiresContext?: boolean;
  requiresLevel: 'L0' | 'L1' | 'L2';
  requiresModelKey: boolean;
  /** Scoring cost class: 'none' (deterministic) or 'model' (a judge call). */
  cost?: string;
  group?: string;
  definition?: string;
  formula?: string;
  direction?: string;
  limits?: string[];
  /** Dataset fields this metric needs; drives the menu's greyed-out state. */
  datasetFields?: string[];
  evidence?: string;
  defaultThreshold: number;
  params: Record<string, unknown>;
}

export interface HumanLabel {
  id: string;
  runId: string;
  runCaseId: string;
  metric: string;
  label: number;
  labeler: string | null;
  note: string | null;
  createdAt: string | null;
  updatedAt: string | null;
}

export interface CalibrationEntry {
  metric: string;
  kind: string | null;
  model: string | null;
  promptVersion: string | null;
  rubricHashes: string[];
  labelled: number;
  paired: number;
  mae: number | null;
  bias: number | null;
  pearson: number | null;
  agreement: number | null;
  kappa: number | null;
}

export interface TargetSummary {
  id: string;
  name: string;
  environment: 'sandbox' | 'dev' | 'staging' | 'production';
  connectorKind: 'http_json' | 'openai_chat' | 'sse_stream' | 'mcp';
  currentVersion: number;
  createdAt: string;
  /** v0.8.0: when an admin authorised this target for adversarial packs. */
  adversarialAuthorizedAt?: string | null;
}

export interface TargetVersion {
  id: string;
  version: number;
  digest: string;
  createdAt: string | null;
}

export interface ProbeResult {
  ok: boolean;
  errorClass: string | null;
  message: string | null;
  status: number | null;
  level?: string | null;
  latencyMs?: number | null;
  outputText?: string | null;
}

export interface DatasetSummary {
  id: string;
  name: string;
  currentVersion: number;
  itemCount: number;
  digest: string;
  createdAt: string;
}

export interface ScoreRow {
  metric: string;
  version: string;
  kind: 'deterministic' | 'model_graded';
  /** `null` means unmeasured — then `unavailableReason` says why. Never a zero. */
  value: number | null;
  passed: boolean | null;
  threshold: number | null;
  reason: string | null;
  unavailableReason: string | null;
  provenance: Record<string, unknown>;
}

export interface CaseRow {
  id: string;
  lineNo: number;
  status: 'pending' | 'running' | 'succeeded' | 'error' | 'skipped' | 'cancelled';
  level: 'L0' | 'L1' | 'L2';
  attempt: number;
  input: unknown;
  expectedOutput: unknown;
  output: unknown;
  outputText: string | null;
  toolCalls: { name?: string; arguments?: unknown }[];
  usage: Record<string, number> | null;
  latencyMs: number | null;
  costUsd: number | null;
  errorClass: string | null;
  errorMessage: string | null;
  scores: ScoreRow[];
}

export interface CoverageRow {
  metric: string;
  kind: 'deterministic' | 'model_graded';
  measured: number;
  passed: number;
  failed: number;
  unavailable: number;
  mean: number | null;
  /** Measured sample behind the mean (equals `measured`). */
  sampleSize?: number;
  /** 95% interval for the mean; absent/null below n=2. */
  ci95?: [number, number] | null;
  passRate?: number | null;
  /** Wilson 95% interval for the pass rate. */
  passRateCi95?: [number, number] | null;
  threshold: number | null;
  reasons: { reason: string; count: number }[];
}

export interface ReliabilityStats {
  errorRate: number | null;
  latencyMs: {
    n: number;
    p50: number | null;
    p95: number | null;
    max: number | null;
    mean: number | null;
  };
}

export interface RunDetail {
  id: string;
  status: 'queued' | 'running' | 'succeeded' | 'failed' | 'cancelled' | 'capped';
  level: 'L0' | 'L1' | 'L2';
  totalCases: number;
  completedCases: number;
  failedCases: number;
  errorCases: number;
  totalCostUsd: number;
  metrics: string[];
  coverage: { metrics: CoverageRow[] };
  reliability?: ReliabilityStats;
  warning: string | null;
  confirmedSideEffects: boolean;
  startedAt: string | null;
  finishedAt: string | null;
  cancelRequestedAt: string | null;
}
