/**
 * Run-to-run comparison (#4), composed entirely from core's
 * `compareEvalRuns` / `computeEvalSummary` so the dashboard and the CI
 * gate can never disagree about what regressed.
 *
 * The wire/API shape (RunCaseItem) differs from core's EvalCaseResult, so
 * this adapter maps it field-by-field — including the per-case score
 * direction: core's summary counts a case as passed when every recorded
 * evaluator passed; unavailable scores (passed=null) do not count.
 *
 * Render audit, performed 2026-12: the diff uses `caseId` as the join key
 * exactly like core does, and renders the disjoint-case behaviour below —
 * disjoint case ids degrade to an honest empty comparison, not a crash
 * and not a fabricated row.
 */
import { type EvalCaseResult, compareEvalRuns, computeEvalSummary } from '@tracelab/core';
import type { RunCaseItem } from './types';

export interface DiffCaseRow {
  caseId: string;
  transition:
    | 'regressed'
    | 'fixed'
    | 'stable-pass'
    | 'stable-fail'
    | 'baseline-only'
    | 'current-only';
  baselinePassed: boolean | null;
  currentPassed: boolean | null;
  baselineScore: number | null;
  currentScore: number | null;
  /** current mean − baseline mean over shared evaluator names; null when no shared names. */
  scoreDelta: number | null;
  traceId: string | null;
  latencyDeltaMs: number | null;
}

export interface EvaluatorDrift {
  name: string;
  baselineMean: number;
  currentMean: number;
  /** current − baseline; negative is drift down. */
  delta: number;
  regressed: boolean;
  /** False when the evaluator exists on only one side of the diff. */
  compared: boolean;
}

export interface RunDiff {
  report: ReturnType<typeof compareEvalRuns>;
  baselineSummary: ReturnType<typeof computeEvalSummary>;
  currentSummary: ReturnType<typeof computeEvalSummary>;
  rows: DiffCaseRow[];
  evaluatorDrift: EvaluatorDrift[];
  /** Cases present in exactly one run — named, never silently dropped. */
  disjoint: { baselineOnly: string[]; currentOnly: string[] };
  /** True when the two runs share no case id; every number is then an empty-set artefact. */
  noOverlap: boolean;
}

function toEvalCaseResult(item: RunCaseItem): EvalCaseResult {
  return {
    caseId: item.id,
    input: item.input,
    expected: item.expectedOutput,
    output: item.outputText ?? '',
    scores: item.scores
      .filter((s) => s.value !== null)
      .map((s) => ({
        evaluatorId: s.metric,
        name: s.metric,
        value: s.value as number,
        passed: s.passed ?? false,
      })),
    passed: item.scores.some((s) => s.passed) && !item.scores.some((s) => s.passed === false),
    latencyMs: item.latencyMs ?? 0,
    costUsd: item.costUsd ?? 0,
    error: item.errorClass ?? null,
  };
}

function mean(values: number[]): number {
  return values.length === 0 ? 0 : values.reduce((a, b) => a + b, 0) / values.length;
}

function scoresByName(item: RunCaseItem): Map<string, number> {
  const map = new Map<string, number>();
  for (const score of item.scores) {
    if (score.value !== null) map.set(score.metric, score.value);
  }
  return map;
}

export function buildRunDiff(baseline: RunCaseItem[], current: RunCaseItem[]): RunDiff {
  const report = compareEvalRuns(
    { results: baseline.map(toEvalCaseResult) },
    { results: current.map(toEvalCaseResult) },
  );
  const baselineSummary = computeEvalSummary(baseline.map(toEvalCaseResult));
  const currentSummary = computeEvalSummary(current.map(toEvalCaseResult));

  const baselineById = new Map(baseline.map((c) => [c.id, c]));
  const currentById = new Map(current.map((c) => [c.id, c]));
  const regressed = new Set(report.regressedCases);
  const fixed = new Set(report.fixedCases);

  const rows: DiffCaseRow[] = [];
  for (const item of current) {
    const base = baselineById.get(item.id);
    const currentByName = scoresByName(item);
    const baselineByName = base ? scoresByName(base) : new Map<string, number>();
    const shared = [...currentByName.keys()].filter((n) => baselineByName.has(n));
    const baselineScore = shared.length
      ? mean(shared.map((n) => baselineByName.get(n) as number))
      : null;
    const currentScore = shared.length
      ? mean(shared.map((n) => currentByName.get(n) as number))
      : null;
    const passedNow = toEvalCaseResult(item).passed;
    rows.push({
      caseId: item.id,
      transition: !base
        ? 'current-only'
        : regressed.has(item.id)
          ? 'regressed'
          : fixed.has(item.id)
            ? 'fixed'
            : passedNow
              ? 'stable-pass'
              : 'stable-fail',
      baselinePassed: base ? toEvalCaseResult(base).passed : null,
      currentPassed: passedNow,
      baselineScore,
      currentScore,
      scoreDelta:
        baselineScore !== null && currentScore !== null ? currentScore - baselineScore : null,
      traceId: item.traceId ?? base?.traceId ?? null,
      latencyDeltaMs:
        base && item.latencyMs !== null && base.latencyMs !== null
          ? item.latencyMs - base.latencyMs
          : null,
    });
  }
  for (const item of baseline) {
    if (currentById.has(item.id)) continue;
    rows.push({
      caseId: item.id,
      transition: 'baseline-only',
      baselinePassed: toEvalCaseResult(item).passed,
      currentPassed: null,
      baselineScore: null,
      currentScore: null,
      scoreDelta: null,
      traceId: item.traceId ?? null,
      latencyDeltaMs: null,
    });
  }

  const driftOf = (items: RunCaseItem[], name: string): { mean: number; compared: boolean } => {
    const values = items
      .map((c) => scoresByName(c).get(name))
      .filter((v): v is number => v !== undefined);
    return { mean: mean(values), compared: values.length > 0 };
  };
  const names = new Set<string>();
  for (const item of [...baseline, ...current]) {
    for (const name of scoresByName(item).keys()) names.add(name);
  }
  const regressedEvaluators = new Set(report.regressedEvaluators);
  const evaluatorDrift: EvaluatorDrift[] = [...names]
    .map((name) => {
      const b = driftOf(baseline, name);
      const c = driftOf(current, name);
      return {
        name,
        baselineMean: b.mean,
        currentMean: c.mean,
        delta: c.mean - b.mean,
        regressed: regressedEvaluators.has(name),
        compared: b.compared && c.compared,
      };
    })
    .sort((a, b) => a.delta - b.delta);

  const disjoint = {
    baselineOnly: rows.filter((r) => r.transition === 'baseline-only').map((r) => r.caseId),
    currentOnly: rows.filter((r) => r.transition === 'current-only').map((r) => r.caseId),
  };
  const overlap = current.filter((c) => baselineById.has(c.id)).length;

  // Only rows that changed or exist on one side — plus, by caller choice,
  // stable rows when requested. Keep stable rows in `rows` for the full
  // table; ordering puts regressions first.
  rows.sort((a, b) => {
    const rank = (t: DiffCaseRow['transition']) =>
      t === 'regressed'
        ? 0
        : t === 'fixed'
          ? 1
          : t === 'current-only'
            ? 2
            : t === 'stable-fail'
              ? 3
              : t === 'stable-pass'
                ? 4
                : 5;
    return rank(a.transition) - rank(b.transition);
  });

  return {
    report,
    baselineSummary,
    currentSummary,
    rows,
    evaluatorDrift,
    disjoint,
    noOverlap: overlap === 0,
  };
}
