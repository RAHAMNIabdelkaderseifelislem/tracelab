/**
 * Continuous reliability gate.
 *
 * Wire this into CI so a prompt change that quietly breaks 3% of traffic fails
 * the pull request instead of reaching users.
 *
 * ```ts
 * const report = assertNoRegression(baselineRun, currentRun, { maxPassRateDrop: 0.02 });
 * console.log(formatRegressionReport(report));
 * ```
 */
import {
  type CompareOptions,
  type EvalCaseResult,
  type RegressionReport,
  compareEvalRuns,
} from '@tracelab/core';

/** Thrown by `assertNoRegression` when the gate fails. */
export class RegressionGateError extends Error {
  constructor(readonly report: RegressionReport) {
    super(
      `TraceLab gate failed: pass rate ${(report.baselinePassRate * 100).toFixed(1)}% -> ${(
        report.currentPassRate * 100
      ).toFixed(1)}%, ${report.regressedCases.length} regressed case(s)`,
    );
    this.name = 'RegressionGateError';
  }
}

/**
 * Compare runs and throw when the current run is worse than the baseline
 * beyond the allowed budgets. Returns the report when the gate passes.
 */
export function assertNoRegression(
  baseline: { results: EvalCaseResult[] },
  current: { results: EvalCaseResult[] },
  options: CompareOptions = {},
): RegressionReport {
  const report = compareEvalRuns(baseline, current, options);
  if (!report.ok) throw new RegressionGateError(report);
  return report;
}

const pct = (value: number): string => `${(value * 100).toFixed(1)}%`;
const delta = (value: number): string => `${value >= 0 ? '+' : ''}${(value * 100).toFixed(1)}pp`;

/** Human-readable, CI-log-friendly summary of a comparison. */
export function formatRegressionReport(report: RegressionReport): string {
  const lines = [
    `${report.ok ? 'PASS' : 'FAIL'} — TraceLab regression gate`,
    `  pass rate : ${pct(report.baselinePassRate)} -> ${pct(report.currentPassRate)} (${delta(report.passRateDelta)})`,
    `  mean score: ${report.baselineAvgScore.toFixed(3)} -> ${report.currentAvgScore.toFixed(3)} (${delta(report.scoreDelta)})`,
  ];
  if (report.regressedCases.length > 0) {
    lines.push(
      `  regressed cases (${report.regressedCases.length}): ${report.regressedCases.join(', ')}`,
    );
  }
  if (report.fixedCases.length > 0) {
    lines.push(`  fixed cases (${report.fixedCases.length}): ${report.fixedCases.join(', ')}`);
  }
  if (report.regressedEvaluators.length > 0) {
    lines.push(`  regressed evaluators: ${report.regressedEvaluators.join(', ')}`);
  }
  return lines.join('\n');
}
