/**
 * Pure statistics used by eval runs and dashboards.
 *
 * Everything here is deterministic and allocation-light so it can run inside a
 * CI gate on every pull request.
 */
import type { EvalCaseResult, EvalSummary, RegressionReport } from './types.js';

/** Arithmetic mean, 0 for an empty list. */
export function mean(values: number[]): number {
  if (values.length === 0) return 0;
  let sum = 0;
  for (const v of values) sum += v;
  return sum / values.length;
}

/**
 * Nearest-rank percentile with linear interpolation between ranks.
 * `p` is `0..100`. Returns 0 for an empty list.
 */
export function percentile(values: number[], p: number): number {
  if (values.length === 0) return 0;
  const clamped = Math.min(100, Math.max(0, p));
  const sorted = [...values].sort((a, b) => a - b);
  if (sorted.length === 1) return sorted[0] as number;
  const rank = (clamped / 100) * (sorted.length - 1);
  const lower = Math.floor(rank);
  const upper = Math.ceil(rank);
  const lo = sorted[lower] as number;
  const hi = sorted[upper] as number;
  if (lower === upper) return lo;
  return lo + (hi - lo) * (rank - lower);
}

/** Mean of the per-case scores, treating a case with no scores as 0. */
export function caseMeanScore(result: EvalCaseResult): number {
  if (result.scores.length === 0) return result.passed ? 1 : 0;
  return mean(result.scores.map((s) => s.value));
}

/** Aggregate an array of case results into the run summary. */
export function computeEvalSummary(results: EvalCaseResult[]): EvalSummary {
  const total = results.length;
  const passed = results.filter((r) => r.passed).length;
  const latencies = results.map((r) => r.latencyMs);
  const totalCostUsd = results.reduce((acc, r) => acc + (r.costUsd || 0), 0);

  return {
    total,
    passed,
    failed: total - passed,
    passRate: total === 0 ? 0 : passed / total,
    avgScore: total === 0 ? 0 : mean(results.map(caseMeanScore)),
    totalCostUsd: Math.round(totalCostUsd * 1e8) / 1e8,
    p50LatencyMs: Math.round(percentile(latencies, 50)),
    p95LatencyMs: Math.round(percentile(latencies, 95)),
  };
}

export interface CompareOptions {
  /** Allowed drop in run pass rate before the run is considered regressed. */
  maxPassRateDrop?: number;
  /**
   * Allowed drop in run mean score. Defaults to `maxPassRateDrop` so a single
   * knob covers overall drift.
   */
  maxScoreDrop?: number;
  /**
   * Allowed drop for any *single* evaluator's mean score. Defaults to 0: one
   * metric quietly degrading is a regression even when the run average holds.
   */
  maxEvaluatorScoreDrop?: number;
}

/**
 * Compare a current run against a baseline run.
 *
 * This is the CI gate: `ok === false` should fail the build. The comparison is
 * intentionally asymmetric — improving on the baseline is never a failure.
 */
export function compareEvalRuns(
  baseline: { results: EvalCaseResult[] },
  current: { results: EvalCaseResult[] },
  options: CompareOptions = {},
): RegressionReport {
  const maxPassRateDrop = options.maxPassRateDrop ?? 0;
  // Mean-score drift behaves like pass-rate drift for callers, so it defaults
  // to the same budget instead of a surprising separate zero.
  const maxScoreDrop = options.maxScoreDrop ?? maxPassRateDrop;
  const maxEvaluatorScoreDrop = options.maxEvaluatorScoreDrop ?? 0;

  const baseSummary = computeEvalSummary(baseline.results);
  const currSummary = computeEvalSummary(current.results);

  const baseById = new Map(baseline.results.map((r) => [r.caseId, r]));
  const regressedCases: string[] = [];
  const fixedCases: string[] = [];

  for (const result of current.results) {
    const base = baseById.get(result.caseId);
    if (!base) continue;
    if (base.passed && !result.passed) regressedCases.push(result.caseId);
    if (!base.passed && result.passed) fixedCases.push(result.caseId);
  }

  // Per-evaluator drift, computed over cases present in both runs.
  const evaluatorScores = (results: EvalCaseResult[]): Map<string, number[]> => {
    const map = new Map<string, number[]>();
    for (const result of results) {
      for (const score of result.scores) {
        const list = map.get(score.name) ?? [];
        list.push(score.value);
        map.set(score.name, list);
      }
    }
    return map;
  };

  const baseEval = evaluatorScores(baseline.results);
  const currEval = evaluatorScores(current.results);
  const regressedEvaluators: string[] = [];

  for (const [name, currValues] of currEval) {
    const baseValues = baseEval.get(name);
    if (!baseValues) continue;
    const delta = mean(currValues) - mean(baseValues);
    if (delta < -Math.abs(maxEvaluatorScoreDrop)) regressedEvaluators.push(name);
  }

  const passRateDelta = currSummary.passRate - baseSummary.passRate;
  const scoreDelta = currSummary.avgScore - baseSummary.avgScore;

  // Improving on the baseline is never a failure; only downward drift is.
  const ok =
    passRateDelta >= -Math.abs(maxPassRateDrop) &&
    scoreDelta >= -Math.abs(maxScoreDrop) &&
    regressedEvaluators.length === 0;

  return {
    ok,
    baselinePassRate: baseSummary.passRate,
    currentPassRate: currSummary.passRate,
    passRateDelta,
    baselineAvgScore: baseSummary.avgScore,
    currentAvgScore: currSummary.avgScore,
    scoreDelta,
    regressedCases: regressedCases.sort(),
    fixedCases: fixedCases.sort(),
    regressedEvaluators: regressedEvaluators.sort(),
  };
}
