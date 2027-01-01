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

export type SpanKind =
  | 'llm'
  | 'tool'
  | 'retriever'
  | 'agent'
  | 'chain'
  | 'embedding'
  | 'event'
  | 'memory'
  | 'guardrail'
  | 'handoff';

export type EvidenceLevel = 'L0' | 'L1' | 'L2';

export interface Span {
  id: string;
  traceId: string;
  parentId?: string | null;
  name: string;
  type: SpanKind;
  /** The component identity the span declared (`tracelab.component.id`); absent when it declared none. */
  componentId?: string | null;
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
  /** How the span's attributes were read (mapping version, recognised/unknown keys). */
  attributesMeta?: Record<string, unknown>;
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

/** One run of a target against a dataset version, as `GET /v1/runs/{id}` returns it. */
export interface RunDetail {
  id: string;
  status: 'pending' | 'running' | 'succeeded' | 'failed' | 'cancelled' | 'capped';
  level: EvidenceLevel;
  evidence?: { level: EvidenceLevel; spans?: number; cases?: number };
  totalCases: number;
  completedCases: number;
  failedCases: number;
  errorCases: number;
  totalCostUsd: number;
  costCapUsd: number | null;
  concurrency: number;
  retries: number;
  datasetVersionId: string;
  targetVersionId: string;
  targetId: string | null;
  startedAt: string | null;
  finishedAt: string | null;
  createdAt: string | null;
}

/** One case row from `GET /v1/runs/{id}/cases`. */
export interface RunCaseItem {
  id: string;
  lineNo: number;
  status: string;
  level: EvidenceLevel;
  replyLevel: EvidenceLevel;
  traceId: string | null;
  spanCount: number;
  /** Dataset tags of the item this case ran (#9 queue filter). */
  tags?: string[];
  input: unknown;
  expectedOutput?: unknown;
  outputText?: string | null;
  latencyMs: number | null;
  costUsd: number | null;
  errorClass?: string | null;
  errorMessage?: string | null;
  scores: Array<{
    metric: string;
    value: number | null;
    passed: boolean | null;
    threshold: number | null;
    reason?: string | null;
    unavailableReason?: string | null;
  }>;
}

/** One suspect of a diagnosis finding: a component when spans justify naming
 * one, a role otherwise; spanIds point at the stored spans behind the claim. */
export interface DiagnosisSuspect {
  component: string | null;
  role: string;
  spanIds: string[];
}

export interface DiagnosisEvidenceRef {
  type: 'span' | 'score' | 'case';
  id: string;
}

export interface DiagnosisFinding {
  kind: string;
  cluster: 'transport' | 'contract' | 'execution';
  confidence: 'high' | 'medium' | 'low';
  source: 'deterministic' | 'model';
  summary: string;
  suggestedCheck: string | null;
  suspects: DiagnosisSuspect[];
  evidence: DiagnosisEvidenceRef[];
}

export interface RejectedClaim {
  kind: string | null;
  summary: string | null;
  spanIds: string[];
  reason: string;
}

/** One case's diagnosis from `GET /v1/runs/{id}/cases/{caseId}/diagnosis`. */
export interface CaseDiagnosis {
  caseId: string;
  runId: string;
  lineNo: number;
  status: string;
  verdict: 'diagnosed' | 'inconclusive' | 'passing';
  localisation: 'internal' | 'partial' | 'none';
  level: EvidenceLevel;
  replyLevel: EvidenceLevel;
  errorClass: string | null;
  findings: DiagnosisFinding[];
  modelFindings: DiagnosisFinding[];
  rejectedClaims: RejectedClaim[];
  attribution: {
    status: 'not_run' | 'completed' | 'unavailable';
    reason: string | null;
    provenance: Record<string, unknown> | null;
  };
  missingEvidence: string[];
  stored: boolean;
}

export interface DiagnosisCluster {
  kind: string;
  cluster: string;
  count: number;
  caseIds: string[];
}

/** The run-level diagnosis roll-up from `GET /v1/runs/{id}/diagnosis`. */
export interface RunDiagnosis {
  runId: string;
  items: CaseDiagnosis[];
  clusters: DiagnosisCluster[];
  summary: { failedCases: number; diagnosed: number; inconclusive: number };
}

export interface ArchitectureComponent {
  id: string;
  kind: string | null;
  name: string | null;
  spanCount: number;
  observed?: boolean;
  inferred?: boolean;
  reason?: string;
  /** Catalog metrics whose evidence a component of this kind produces (v0.5.0). */
  unlocks?: string[];
}

export interface ArchitectureEdge {
  from: string;
  to: string;
  relation?: string | null;
  count: number;
  observed?: boolean;
}

/** `GET /v1/runs/{id}/architecture` — declared vs observed, with the gaps named. */
export interface ArchitectureReport {
  runId: string;
  targetId: string;
  targetVersion: number;
  traceIds: string[];
  declared: { components: ArchitectureComponent[]; edges: ArchitectureEdge[] };
  observed: { components: ArchitectureComponent[]; edges: ArchitectureEdge[] };
  gaps: {
    missing: ArchitectureComponent[];
    neverExercised: ArchitectureComponent[];
    unexpected: ArchitectureComponent[];
    unobservedEdges: ArchitectureEdge[];
  };
  summary: {
    declaredComponents: number;
    observedComponents: number;
    missing: number;
    neverExercised: number;
    unexpected: number;
    unobservedEdges: number;
    spans: number;
    complete: boolean;
  };
}
