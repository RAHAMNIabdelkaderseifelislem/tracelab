import Link from 'next/link';

import { Badge } from '@/components/ui/badge';
import { Card } from '@/components/ui/card';
import { getRunCases, getRuns } from '@/lib/api';
import { fmtMs, fmtUsd } from '@/lib/format';
import { type DiffCaseRow, buildRunDiff } from '@/lib/run-diff';

export const dynamic = 'force-dynamic';

const TRANSITION_BADGE: Record<DiffCaseRow['transition'], string> = {
  regressed: 'pass → fail',
  fixed: 'fail → pass',
  'stable-pass': 'pass',
  'stable-fail': 'fail',
  'baseline-only': 'baseline only',
  'current-only': 'current only',
};

function delta(value: number | null, digits = 2, suffix = ''): string {
  if (value === null) return '—';
  const sign = value > 0 ? '+' : '';
  return `${sign}${value.toFixed(digits)}${suffix}`;
}

export default async function CompareRunsPage({
  searchParams,
}: {
  searchParams: Promise<{ base?: string; current?: string }>;
}) {
  const params = await searchParams;
  const { data: runs, demo } = await getRuns(30);
  const baseId = params.base ?? '';
  const currentId = params.current ?? '';

  let diff: ReturnType<typeof buildRunDiff> | null = null;
  if (baseId && currentId) {
    const [baselineCases, currentCases] = await Promise.all([
      getRunCases(baseId),
      getRunCases(currentId),
    ]);
    diff = buildRunDiff(baselineCases, currentCases);
  }

  const options = runs.map((r) => (
    <option key={r.id} value={r.id}>
      {r.id} · {r.status} · {fmtTimeShort(r.createdAt)}
    </option>
  ));

  return (
    <div className="space-y-4">
      <div>
        <h1 className="text-xl font-semibold tracking-tight">Compare runs</h1>
        <p className="mt-1 text-sm text-muted-foreground">
          Two runs side by side, judged by the same core comparison the CI gate uses — so the
          dashboard and the build can never disagree about what regressed.
        </p>
      </div>

      <Card className="p-4">
        <form method="get" className="flex flex-wrap items-end gap-3">
          <label className="flex flex-col gap-1 text-xs text-muted-foreground">
            Baseline run
            <select
              name="base"
              defaultValue={baseId}
              className="rounded-md border border-border bg-background px-2 py-1.5 text-sm text-foreground"
            >
              <option value="">Select a run…</option>
              {options}
            </select>
          </label>
          <label className="flex flex-col gap-1 text-xs text-muted-foreground">
            Current run
            <select
              name="current"
              defaultValue={currentId}
              className="rounded-md border border-border bg-background px-2 py-1.5 text-sm text-foreground"
            >
              <option value="">Select a run…</option>
              {options}
            </select>
          </label>
          <button
            type="submit"
            className="rounded-md bg-primary px-3 py-1.5 text-sm font-medium text-primary-foreground"
          >
            Compare
          </button>
          {demo ? <Badge variant="muted">demo mode — no API configured</Badge> : null}
        </form>
      </Card>

      {!diff ? (
        <Card className="p-8 text-center">
          <p className="text-sm text-muted-foreground">
            Pick a baseline and a current run to see pass-rate, score, latency and cost deltas,
            per-case transitions and evaluator drift.
          </p>
        </Card>
      ) : (
        <>
          {diff.noOverlap ? (
            <Card className="border-destructive/40 p-4">
              <p className="text-sm">
                <strong>These runs share no case ids.</strong> Every delta below is an empty-set
                artefact (0% overlap), not a measurement. The cases are listed as baseline-only /
                current-only so the mismatch is visible instead of silent.
              </p>
            </Card>
          ) : null}

          <div className="grid gap-4 md:grid-cols-2">
            <Card className="p-4">
              <div className="flex items-center justify-between">
                <h2 className="text-sm font-semibold">Verdict (CI-gate comparison)</h2>
                <Badge variant={diff.report.ok ? 'success' : 'destructive'}>
                  {diff.report.ok ? 'no regression' : 'regressed'}
                </Badge>
              </div>
              <p className="mt-2 text-sm text-muted-foreground">
                Pass→fail: {diff.report.regressedCases.length} · fail→pass:{' '}
                {diff.report.fixedCases.length} · regressed evaluators:{' '}
                {diff.report.regressedEvaluators.length}
              </p>
            </Card>

            <Card className="overflow-hidden">
              <table className="w-full text-sm">
                <thead>
                  <tr className="border-b border-border/60 text-left text-[11px] uppercase tracking-wide text-muted-foreground">
                    <th className="px-4 py-2 font-medium">Metric</th>
                    <th className="px-4 py-2 font-medium">Baseline</th>
                    <th className="px-4 py-2 font-medium">Current</th>
                    <th className="px-4 py-2 font-medium">Δ</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-border/40">
                  <tr>
                    <td className="px-4 py-2">Pass rate</td>
                    <td className="px-4 py-2">{pct(diff.baselineSummary.passRate)}</td>
                    <td className="px-4 py-2">{pct(diff.currentSummary.passRate)}</td>
                    <td className="px-4 py-2">{delta(diff.report.passRateDelta, 3)}</td>
                  </tr>
                  <tr>
                    <td className="px-4 py-2">Mean score</td>
                    <td className="px-4 py-2">{diff.baselineSummary.avgScore.toFixed(3)}</td>
                    <td className="px-4 py-2">{diff.currentSummary.avgScore.toFixed(3)}</td>
                    <td className="px-4 py-2">{delta(diff.report.scoreDelta, 3)}</td>
                  </tr>
                  <tr>
                    <td className="px-4 py-2">p95 latency</td>
                    <td className="px-4 py-2">{fmtMs(diff.baselineSummary.p95LatencyMs)}</td>
                    <td className="px-4 py-2">{fmtMs(diff.currentSummary.p95LatencyMs)}</td>
                    <td className="px-4 py-2">
                      {delta(
                        diff.currentSummary.p95LatencyMs - diff.baselineSummary.p95LatencyMs,
                        0,
                        ' ms',
                      )}
                    </td>
                  </tr>
                  <tr>
                    <td className="px-4 py-2">Total cost</td>
                    <td className="px-4 py-2">{fmtUsd(diff.baselineSummary.totalCostUsd)}</td>
                    <td className="px-4 py-2">{fmtUsd(diff.currentSummary.totalCostUsd)}</td>
                    <td className="px-4 py-2">
                      {delta(
                        diff.currentSummary.totalCostUsd - diff.baselineSummary.totalCostUsd,
                        4,
                        ' USD',
                      )}
                    </td>
                  </tr>
                </tbody>
              </table>
            </Card>
          </div>

          <Card className="overflow-hidden">
            <h2 className="px-4 pt-3 text-sm font-semibold">Evaluator drift</h2>
            <table className="mt-2 w-full text-sm">
              <thead>
                <tr className="border-b border-border/60 text-left text-[11px] uppercase tracking-wide text-muted-foreground">
                  <th className="px-4 py-2 font-medium">Evaluator</th>
                  <th className="px-4 py-2 font-medium">Baseline mean</th>
                  <th className="px-4 py-2 font-medium">Current mean</th>
                  <th className="px-4 py-2 font-medium">Δ</th>
                  <th className="px-4 py-2 font-medium" />
                </tr>
              </thead>
              <tbody className="divide-y divide-border/40">
                {diff.evaluatorDrift.map((d) => (
                  <tr key={d.name}>
                    <td className="px-4 py-2 font-mono text-xs">{d.name}</td>
                    <td className="px-4 py-2">{d.compared ? d.baselineMean.toFixed(3) : '—'}</td>
                    <td className="px-4 py-2">{d.compared ? d.currentMean.toFixed(3) : '—'}</td>
                    <td className="px-4 py-2">{d.compared ? delta(d.delta, 3) : '—'}</td>
                    <td className="px-4 py-2">
                      {d.regressed ? (
                        <Badge variant="destructive">drifted down</Badge>
                      ) : d.compared ? null : (
                        <Badge variant="muted">one side only</Badge>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </Card>

          <Card className="overflow-hidden">
            <h2 className="px-4 pt-3 text-sm font-semibold">Per-case transitions</h2>
            <table className="mt-2 w-full text-sm">
              <thead>
                <tr className="border-b border-border/60 text-left text-[11px] uppercase tracking-wide text-muted-foreground">
                  <th className="px-4 py-2 font-medium">Case</th>
                  <th className="px-4 py-2 font-medium">Transition</th>
                  <th className="px-4 py-2 font-medium">Score (base → current)</th>
                  <th className="px-4 py-2 font-medium">Δ score</th>
                  <th className="px-4 py-2 font-medium">Δ latency</th>
                  <th className="px-4 py-2 font-medium">Trace</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border/40">
                {diff.rows.map((row) => (
                  <tr key={row.caseId}>
                    <td className="px-4 py-2 font-mono text-xs">{row.caseId}</td>
                    <td className="px-4 py-2">
                      <Badge
                        variant={
                          row.transition === 'regressed'
                            ? 'destructive'
                            : row.transition === 'fixed'
                              ? 'success'
                              : row.transition === 'stable-pass'
                                ? 'default'
                                : 'muted'
                        }
                      >
                        {TRANSITION_BADGE[row.transition]}
                      </Badge>
                    </td>
                    <td className="px-4 py-2">
                      {row.baselineScore !== null ? row.baselineScore.toFixed(2) : '—'} →{' '}
                      {row.currentScore !== null ? row.currentScore.toFixed(2) : '—'}
                    </td>
                    <td className="px-4 py-2">{delta(row.scoreDelta, 2)}</td>
                    <td className="px-4 py-2">
                      {row.latencyDeltaMs !== null ? delta(row.latencyDeltaMs, 0, ' ms') : '—'}
                    </td>
                    <td className="px-4 py-2">
                      {row.traceId ? (
                        <Link
                          href={`/traces/${row.traceId}`}
                          className="text-primary hover:underline"
                        >
                          trace
                        </Link>
                      ) : (
                        '—'
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </Card>

          {diff.disjoint.baselineOnly.length > 0 || diff.disjoint.currentOnly.length > 0 ? (
            <Card className="p-4 text-sm text-muted-foreground">
              <p>
                Baseline-only cases: {diff.disjoint.baselineOnly.join(', ') || '—'} · Current-only
                cases: {diff.disjoint.currentOnly.join(', ') || '—'}
              </p>
            </Card>
          ) : null}
        </>
      )}
    </div>
  );
}

function pct(value: number): string {
  return `${(value * 100).toFixed(1)}%`;
}

function fmtTimeShort(iso: string | null): string {
  return iso ? iso.slice(0, 16).replace('T', ' ') : '';
}
