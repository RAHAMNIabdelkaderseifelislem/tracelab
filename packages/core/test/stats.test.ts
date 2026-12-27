import { describe, expect, it } from 'vitest';
import {
  caseMeanScore,
  compareEvalRuns,
  computeEvalSummary,
  mean,
  percentile,
} from '../src/stats.js';
import type { EvalCaseResult } from '../src/types.js';

function makeCase(
  caseId: string,
  passed: boolean,
  score: number,
  latencyMs = 100,
  evaluatorName = 'exact-match',
): EvalCaseResult {
  return {
    caseId,
    input: `in-${caseId}`,
    output: 'out',
    scores: [{ evaluatorId: 'ev_1', name: evaluatorName, value: score, passed }],
    passed,
    latencyMs,
    costUsd: 0.001,
  };
}

describe('mean / percentile', () => {
  it('handles empty input', () => {
    expect(mean([])).toBe(0);
    expect(percentile([], 95)).toBe(0);
  });

  it('computes mean', () => {
    expect(mean([1, 2, 3])).toBe(2);
  });

  it('interpolates percentiles', () => {
    expect(percentile([10, 20, 30], 50)).toBe(20);
    expect(percentile([10, 20, 30, 40], 50)).toBe(25);
    expect(percentile([5], 99)).toBe(5);
    expect(percentile([1, 2, 3], 100)).toBe(3);
  });
});

describe('computeEvalSummary', () => {
  it('aggregates pass rate, score, cost and latency', () => {
    const summary = computeEvalSummary([
      makeCase('a', true, 1, 100),
      makeCase('b', false, 0, 200),
      makeCase('c', true, 0.5, 300),
    ]);
    expect(summary.total).toBe(3);
    expect(summary.passed).toBe(2);
    expect(summary.failed).toBe(1);
    expect(summary.passRate).toBeCloseTo(2 / 3);
    expect(summary.avgScore).toBeCloseTo(0.5);
    expect(summary.totalCostUsd).toBeCloseTo(0.003);
    expect(summary.p50LatencyMs).toBe(200);
  });

  it('is safe with no cases', () => {
    const summary = computeEvalSummary([]);
    expect(summary).toMatchObject({ total: 0, passRate: 0, avgScore: 0, p50LatencyMs: 0 });
  });

  it('treats a case with no scores as a pass/fail flag', () => {
    const bare: EvalCaseResult = {
      caseId: 'x',
      input: 1,
      output: 2,
      scores: [],
      passed: true,
      latencyMs: 1,
      costUsd: 0,
    };
    expect(caseMeanScore(bare)).toBe(1);
  });
});

describe('compareEvalRuns', () => {
  const baseline = {
    results: [makeCase('a', true, 1), makeCase('b', true, 1), makeCase('c', false, 0.2)],
  };

  it('passes an identical run', () => {
    const report = compareEvalRuns(baseline, baseline);
    expect(report.ok).toBe(true);
    expect(report.passRateDelta).toBe(0);
    expect(report.regressedCases).toEqual([]);
  });

  it('flags a newly failing case as a regression', () => {
    const current = {
      results: [makeCase('a', false, 0), makeCase('b', true, 1), makeCase('c', false, 0.2)],
    };
    const report = compareEvalRuns(baseline, current);
    expect(report.ok).toBe(false);
    expect(report.regressedCases).toEqual(['a']);
  });

  it('tolerates regressions inside the allowed budget', () => {
    const current = {
      results: [makeCase('a', false, 0), makeCase('b', true, 1), makeCase('c', false, 0.2)],
    };
    const report = compareEvalRuns(baseline, current, {
      maxPassRateDrop: 0.5,
      maxEvaluatorScoreDrop: 0.5,
    });
    expect(report.ok).toBe(true);
    // The case is still reported so reviewers see it even inside the budget.
    expect(report.regressedCases).toEqual(['a']);
  });

  it('reports fixed cases without failing the gate', () => {
    const current = {
      results: [makeCase('a', true, 1), makeCase('b', true, 1), makeCase('c', true, 1)],
    };
    const report = compareEvalRuns(baseline, current);
    expect(report.ok).toBe(true);
    expect(report.fixedCases).toEqual(['c']);
  });

  it('detects per-evaluator drift', () => {
    const base = { results: [makeCase('a', true, 0.9, 100, 'toxicity')] };
    const curr = { results: [makeCase('a', true, 0.4, 100, 'toxicity')] };
    const report = compareEvalRuns(base, curr, { maxScoreDrop: 1 });
    expect(report.regressedEvaluators).toEqual(['toxicity']);
    expect(report.ok).toBe(false);
  });

  it('ignores cases that exist only in the current run', () => {
    const current = { results: [...baseline.results, makeCase('new', true, 1)] };
    const report = compareEvalRuns(baseline, current);
    expect(report.regressedCases).toEqual([]);
    expect(report.ok).toBe(true);
  });
});
