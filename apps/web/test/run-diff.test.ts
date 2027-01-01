import { describe, expect, it } from 'vitest';
import { buildRunDiff } from '../lib/run-diff.js';
import type { RunCaseItem } from '../lib/types.js';

function item(
  id: string,
  scores: Array<{ metric: string; value: number | null; passed: boolean | null }>,
  extra: Partial<RunCaseItem> = {},
): RunCaseItem {
  return {
    id,
    lineNo: 1,
    status: 'succeeded',
    level: 'L2',
    replyLevel: 'L2',
    traceId: null,
    spanCount: 3,
    input: {},
    latencyMs: 100,
    costUsd: 0.001,
    scores: scores.map((s) => ({ threshold: null, ...s })),
    ...extra,
  } as RunCaseItem;
}

describe('buildRunDiff', () => {
  it('names pass→fail and fail→pass via the core comparison', () => {
    const baseline = [
      item('c1', [{ metric: 'contains', value: 1, passed: true }]),
      item('c2', [{ metric: 'contains', value: 0, passed: false }]),
    ];
    const current = [
      item('c1', [{ metric: 'contains', value: 0, passed: false }], { traceId: 'tr-1' }),
      item('c2', [{ metric: 'contains', value: 1, passed: true }]),
    ];
    const diff = buildRunDiff(baseline, current);
    expect(diff.report.regressedCases).toEqual(['c1']);
    expect(diff.report.fixedCases).toEqual(['c2']);
    const regressed = diff.rows.find((r) => r.caseId === 'c1');
    expect(regressed?.transition).toBe('regressed');
    expect(regressed?.traceId).toBe('tr-1');
    expect(diff.noOverlap).toBe(false);
  });

  it('renders disjoint case ids honestly instead of fabricating rows', () => {
    const baseline = [item('a1', [{ metric: 'contains', value: 1, passed: true }])];
    const current = [item('b9', [{ metric: 'contains', value: 1, passed: true }])];
    const diff = buildRunDiff(baseline, current);
    expect(diff.noOverlap).toBe(true);
    expect(diff.disjoint.baselineOnly).toEqual(['a1']);
    expect(diff.disjoint.currentOnly).toEqual(['b9']);
    expect(diff.rows).toHaveLength(2);
  });

  it('surfaces evaluator drift through the core report', () => {
    const baseline = [item('c1', [{ metric: 'tone', value: 0.9, passed: true }])];
    const current = [item('c1', [{ metric: 'tone', value: 0.4, passed: false }])];
    const diff = buildRunDiff(baseline, current);
    expect(diff.report.regressedEvaluators).toContain('tone');
    const drift = diff.evaluatorDrift.find((d) => d.name === 'tone');
    expect(drift?.regressed).toBe(true);
    expect(drift?.delta).toBeCloseTo(-0.5);
  });
});
