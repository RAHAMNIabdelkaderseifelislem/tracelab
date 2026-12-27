import { getEvalRuns } from '@/lib/api';
import { fmtMs, fmtRelative, fmtTime, fmtUsd } from '@/lib/format';
import { DemoBanner, EmptyState, PassRate, StatusPill } from '../components';

export const dynamic = 'force-dynamic';

export default async function EvalsPage() {
  const { data: runs, demo } = await getEvalRuns();

  return (
    <main>
      <h1>Evaluations</h1>
      <p className="sub">
        Eval runs score a dataset against your application and gate releases on regressions.
      </p>

      <DemoBanner show={demo} />

      {runs.length === 0 ? (
        <EmptyState title="No eval runs yet">
          Use <code>runEval()</code> from <code>@tracelab/evaluators</code> to score a dataset, then
          gate CI with <code>assertNoRegression()</code>.
        </EmptyState>
      ) : (
        <section className="card">
          <table>
            <thead>
              <tr>
                <th>Run</th>
                <th>Status</th>
                <th>Pass rate</th>
                <th>Cases</th>
                <th>Mean score</th>
                <th>p50</th>
                <th>p95</th>
                <th>Cost</th>
                <th>Started</th>
              </tr>
            </thead>
            <tbody>
              {runs.map((run) => (
                <tr key={run.id}>
                  <td>
                    {run.name}
                    <div className="mono muted" style={{ fontSize: 11.5 }}>
                      {run.id}
                    </div>
                  </td>
                  <td>
                    <StatusPill status={run.status} />
                  </td>
                  <td>
                    <PassRate value={run.summary.passRate} />
                  </td>
                  <td className="mono muted">
                    {run.summary.passed}/{run.summary.total}
                  </td>
                  <td className="mono">{run.summary.avgScore.toFixed(3)}</td>
                  <td className="mono muted">{fmtMs(run.summary.p50LatencyMs)}</td>
                  <td className="mono muted">{fmtMs(run.summary.p95LatencyMs)}</td>
                  <td className="mono">{fmtUsd(run.summary.totalCostUsd)}</td>
                  <td
                    className="muted"
                    style={{ whiteSpace: 'nowrap' }}
                    title={fmtTime(run.startedAt)}
                  >
                    {fmtRelative(run.startedAt)}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </section>
      )}

      <section className="card" style={{ marginTop: 22 }}>
        <h2>How the gate works</h2>
        <p className="muted" style={{ marginTop: 0 }}>
          A run is compared against a baseline. The build fails when the pass rate or mean score
          drops beyond your budget, or when any single evaluator degrades. Improvements never fail.
        </p>
        <pre className="payload">{`import { runEval, exactMatch } from '@tracelab/evaluators';
import { assertNoRegression, formatRegressionReport } from '@tracelab/evaluators';

const run = await runEval({ name: 'nightly', cases, target, evaluators: [exactMatch()] });
const report = assertNoRegression(baseline, run, { maxPassRateDrop: 0.02 });
console.log(formatRegressionReport(report));`}</pre>
      </section>
    </main>
  );
}
