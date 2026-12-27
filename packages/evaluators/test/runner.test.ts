import { describe, expect, it, vi } from 'vitest';
import { contains, exactMatch } from '../src/deterministic.js';
import { RegressionGateError, assertNoRegression, formatRegressionReport } from '../src/gate.js';
import { runEval } from '../src/runner.js';

const cases = [
  { id: 'c1', input: 'capital of France?', expected: 'Paris' },
  { id: 'c2', input: 'capital of Spain?', expected: 'Madrid' },
];

describe('runEval', () => {
  it('scores every case and summarises the run', async () => {
    const run = await runEval({
      name: 'capitals',
      cases,
      target: ({ expected }) => ({ output: expected }),
      evaluators: [exactMatch()],
    });

    expect(run.status).toBe('completed');
    expect(run.results).toHaveLength(2);
    expect(run.summary).toMatchObject({ total: 2, passed: 2, failed: 0, passRate: 1 });
    expect(run.summary.avgScore).toBe(1);
    expect(run.id).toMatch(/^evr_/);
  });

  it('records failing cases without aborting', async () => {
    const run = await runEval({
      name: 'capitals',
      cases,
      target: ({ input }) => ({ output: String(input).includes('France') ? 'Paris' : 'Barcelona' }),
      evaluators: [exactMatch()],
    });
    expect(run.summary).toMatchObject({ passed: 1, failed: 1, passRate: 0.5 });
    expect(run.results.find((r) => r.caseId === 'c2')?.passed).toBe(false);
  });

  it('captures target errors as failed cases', async () => {
    const run = await runEval({
      name: 'boom',
      cases,
      target: () => {
        throw new Error('model timeout');
      },
      evaluators: [exactMatch()],
    });
    expect(run.results[0]?.error).toBe('model timeout');
    expect(run.results[0]?.passed).toBe(false);
    expect(run.summary.failed).toBe(2);
  });

  it('survives an evaluator that throws', async () => {
    const broken = {
      id: 'ev_broken',
      name: 'broken',
      kind: 'deterministic' as const,
      evaluate: () => {
        throw new Error('kaboom');
      },
    };
    const run = await runEval({
      name: 'broken-eval',
      cases: [cases[0]!],
      target: () => ({ output: 'Paris' }),
      evaluators: [broken, exactMatch()],
    });
    expect(run.results[0]?.scores[0]?.reason).toContain('evaluator error: kaboom');
    // The healthy evaluator still ran.
    expect(run.results[0]?.scores[1]?.value).toBe(1);
  });

  it('applies the case pass threshold to the mean score', async () => {
    const run = await runEval({
      name: 'threshold',
      cases: [{ id: 'c1', input: 'q', expected: ['a', 'b'] }],
      target: () => ({ output: 'a only' }),
      evaluators: [contains({ requireAll: false })],
      passThreshold: 0.9,
    });
    expect(run.results[0]?.scores[0]?.value).toBe(0.5);
    expect(run.results[0]?.passed).toBe(false);
  });

  it('honours target-reported latency and cost', async () => {
    const run = await runEval({
      name: 'measure',
      cases: [cases[0]!],
      target: () => ({ output: 'Paris', latencyMs: 42, costUsd: 0.0012 }),
      evaluators: [exactMatch()],
    });
    expect(run.results[0]?.latencyMs).toBe(42);
    expect(run.results[0]?.costUsd).toBeCloseTo(0.0012);
    expect(run.summary.totalCostUsd).toBeCloseTo(0.0012);
  });

  it('runs cases concurrently and reports progress', async () => {
    const seen: string[] = [];
    let inFlight = 0;
    let peak = 0;
    const run = await runEval({
      name: 'concurrency',
      cases: Array.from({ length: 10 }, (_, i) => ({ id: `c${i}`, input: i, expected: i })),
      target: async ({ input }) => {
        inFlight += 1;
        peak = Math.max(peak, inFlight);
        await new Promise((resolve) => setTimeout(resolve, 5));
        inFlight -= 1;
        return { output: input };
      },
      evaluators: [exactMatch()],
      concurrency: 3,
      onCaseComplete: (result, index, total) => {
        seen.push(`${index}/${total}`);
        expect(result.caseId).toBeDefined();
      },
    });
    expect(peak).toBeLessThanOrEqual(3);
    expect(peak).toBeGreaterThan(1);
    expect(seen).toHaveLength(10);
    expect(run.summary.total).toBe(10);
  });

  it('generates stable ids when cases omit them', async () => {
    const run = await runEval({
      name: 'anonymous',
      cases: [{ input: 'q', expected: 'a' }],
      target: () => ({ output: 'a' }),
      evaluators: [exactMatch()],
    });
    expect(run.results[0]?.caseId).toMatch(/^dit_/);
  });

  it('uses an injectable clock', async () => {
    const fixed = new Date('2026-03-01T10:00:00.000Z');
    const run = await runEval({
      name: 'clock',
      cases: [cases[0]!],
      target: () => ({ output: 'Paris' }),
      evaluators: [exactMatch()],
      now: () => fixed,
    });
    expect(run.startedAt).toBe(fixed.toISOString());
    expect(run.finishedAt).toBe(fixed.toISOString());
  });
});

describe('regression gate', () => {
  const baseline = {
    results: [
      {
        caseId: 'c1',
        input: 'q',
        output: 'Paris',
        scores: [{ evaluatorId: 'ev_exact_match', name: 'exact-match', value: 1, passed: true }],
        passed: true,
        latencyMs: 10,
        costUsd: 0,
      },
      {
        caseId: 'c2',
        input: 'q',
        output: 'Madrid',
        scores: [{ evaluatorId: 'ev_exact_match', name: 'exact-match', value: 1, passed: true }],
        passed: true,
        latencyMs: 10,
        costUsd: 0,
      },
    ],
  };

  it('passes an unchanged run', () => {
    const report = assertNoRegression(baseline, baseline);
    expect(report.ok).toBe(true);
    expect(formatRegressionReport(report)).toContain('PASS');
  });

  it('throws when a case regresses', () => {
    const degraded = structuredClone(baseline);
    degraded.results[1]!.passed = false;
    degraded.results[1]!.scores[0]!.value = 0;
    degraded.results[1]!.scores[0]!.passed = false;

    expect(() => assertNoRegression(baseline, degraded)).toThrow(RegressionGateError);
    try {
      assertNoRegression(baseline, degraded);
    } catch (error) {
      const gate = error as RegressionGateError;
      expect(gate.report.regressedCases).toEqual(['c2']);
      const text = formatRegressionReport(gate.report);
      expect(text).toContain('FAIL');
      expect(text).toContain('c2');
    }
  });

  it('allows drift inside an explicit budget', () => {
    const degraded = structuredClone(baseline);
    degraded.results[1]!.passed = false;
    degraded.results[1]!.scores[0]!.value = 0;
    const report = assertNoRegression(baseline, degraded, {
      maxPassRateDrop: 0.6,
      maxEvaluatorScoreDrop: 0.6,
    });
    expect(report.ok).toBe(true);
    expect(report.regressedCases).toEqual(['c2']);
  });
});
