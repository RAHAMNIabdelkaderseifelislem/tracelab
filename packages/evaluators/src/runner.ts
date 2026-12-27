/**
 * The eval runner: dataset in, `EvalRun` out.
 *
 * The runner is deliberately transport-agnostic. `target` is any function that
 * produces an output for a case — a real model call, a prompt chain, a local
 * stub. That is what makes the same runner usable in CI and in production
 * shadow traffic.
 */
import {
  type EvalCaseResult,
  type EvalRun,
  type EvalRunStatus,
  type EvalSummary,
  computeEvalSummary,
  ids,
  nowIso,
  startTimer,
} from '@tracelab/core';
import type { Evaluator } from './types.js';

export interface EvalCase {
  /** Stable id; generated when omitted. Keep it stable across runs so the
   * regression gate can line cases up. */
  id?: string;
  input: unknown;
  expected?: unknown;
  metadata?: Record<string, unknown>;
}

export interface EvalTargetContext {
  input: unknown;
  expected?: unknown;
  metadata?: Record<string, unknown>;
  caseId: string;
}

export interface EvalTargetResult {
  output: unknown;
  /** Override the measured wall-clock latency. */
  latencyMs?: number;
  costUsd?: number;
  /** Extra context for evaluators (retrieved docs, model name...). */
  metadata?: Record<string, unknown>;
}

export type EvalTarget = (
  context: EvalTargetContext,
) => Promise<EvalTargetResult> | EvalTargetResult;

export interface RunEvalOptions {
  /** Run name shown in the dashboard. */
  name: string;
  /** Tenant bucket. Default `default`. */
  projectId?: string;
  /** Dataset this run belongs to. Defaults to the run name. */
  datasetId?: string;
  cases: EvalCase[];
  target: EvalTarget;
  evaluators: Evaluator[];
  /** A case passes when its mean score is at or above this value. Default 0.5. */
  passThreshold?: number;
  /** Cases evaluated in parallel. Default 4. */
  concurrency?: number;
  metadata?: Record<string, unknown>;
  /** Injectable clock for deterministic tests. */
  now?: () => Date;
  /** Called after each case settles, for progress reporting. */
  onCaseComplete?: (result: EvalCaseResult, index: number, total: number) => void;
}

/** Run every case through the target and score it. */
export async function runEval(options: RunEvalOptions): Promise<EvalRun> {
  const startedAt = (options.now?.() ?? new Date()).toISOString();
  const passThreshold = options.passThreshold ?? 0.5;
  const concurrency = Math.max(1, Math.min(options.concurrency ?? 4, 32));
  const projectId = options.projectId ?? 'default';
  const datasetId = options.datasetId ?? options.name;

  const results: EvalCaseResult[] = new Array(options.cases.length);
  let cursor = 0;
  let completed = 0;

  const worker = async (): Promise<void> => {
    for (;;) {
      const index = cursor;
      cursor += 1;
      if (index >= options.cases.length) return;
      const evalCase = options.cases[index] as EvalCase;
      const result = await runCase(evalCase, options, passThreshold, projectId);
      results[index] = result;
      completed += 1;
      options.onCaseComplete?.(result, completed, options.cases.length);
    }
  };

  const workers = Array.from(
    { length: Math.min(concurrency, Math.max(1, options.cases.length)) },
    worker,
  );
  await Promise.all(workers);

  const finishedAt = (options.now?.() ?? new Date()).toISOString();
  const summary: EvalSummary = computeEvalSummary(results);

  return {
    id: ids.evalRun(),
    projectId,
    name: options.name,
    datasetId,
    status: 'completed' satisfies EvalRunStatus,
    startedAt,
    finishedAt,
    passThreshold,
    results,
    summary,
    ...(options.metadata ? { metadata: options.metadata } : {}),
  };
}

async function runCase(
  evalCase: EvalCase,
  options: RunEvalOptions,
  passThreshold: number,
  projectId: string,
): Promise<EvalCaseResult> {
  const caseId = evalCase.id ?? ids.datasetItem();
  const timer = startTimer();

  let output: unknown = null;
  let latencyMs = 0;
  let costUsd = 0;
  let error: string | null = null;
  let targetMetadata: Record<string, unknown> | undefined = evalCase.metadata;

  try {
    const result = await options.target({
      input: evalCase.input,
      expected: evalCase.expected,
      metadata: evalCase.metadata,
      caseId,
    });
    output = result.output;
    latencyMs = result.latencyMs ?? timer();
    costUsd = result.costUsd ?? 0;
    targetMetadata = { ...evalCase.metadata, ...result.metadata };
  } catch (cause) {
    error = cause instanceof Error ? cause.message : String(cause);
    latencyMs = timer();
  }

  const scores: EvalCaseResult['scores'] = [];
  if (error === null) {
    for (const evaluator of options.evaluators) {
      try {
        const outcome = await evaluator.evaluate({
          input: evalCase.input,
          expected: evalCase.expected,
          output,
          metadata: targetMetadata,
          latencyMs,
          costUsd,
        });
        scores.push({
          evaluatorId: evaluator.id,
          name: evaluator.name,
          value: Math.min(1, Math.max(0, outcome.score)),
          passed: outcome.passed,
          reason: outcome.reason ?? null,
        });
      } catch (cause) {
        // A broken evaluator must not take down the run: record it as a
        // failed score and surface the message.
        scores.push({
          evaluatorId: evaluator.id,
          name: evaluator.name,
          value: 0,
          passed: false,
          reason: `evaluator error: ${cause instanceof Error ? cause.message : String(cause)}`,
        });
      }
    }
  }

  const meanScore =
    scores.length === 0 ? 0 : scores.reduce((acc, score) => acc + score.value, 0) / scores.length;

  void projectId;

  return {
    caseId,
    input: evalCase.input,
    ...(evalCase.expected !== undefined ? { expected: evalCase.expected } : {}),
    output,
    scores,
    passed: error === null && scores.length > 0 && meanScore >= passThreshold,
    latencyMs: Math.round(latencyMs),
    costUsd,
    error,
  };
}
