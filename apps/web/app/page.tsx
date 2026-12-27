import { getEvalRuns, getStats, getTraces } from '@/lib/api';
import { fmtMs, fmtNum, fmtPct, fmtRelative, fmtUsd } from '@/lib/format';
import Link from 'next/link';
import {
  DemoBanner,
  EmptyState,
  Metric,
  ModelTable,
  PassRate,
  ScoreTable,
  StatusPill,
} from './components';

export const dynamic = 'force-dynamic';

export default async function OverviewPage() {
  const [stats, traces, runs] = await Promise.all([getStats(), getTraces(), getEvalRuns()]);
  const demo = stats.demo || traces.demo || runs.demo;
  const latestRun = runs.data[0];

  return (
    <main>
      <h1>Overview</h1>
      <p className="sub">
        Last {stats.data.windowHours}h across project{' '}
        <code className="mono">{stats.data.projectId}</code>
      </p>

      <DemoBanner show={demo} />

      <div className="grid">
        <Metric
          label="Traces"
          value={fmtNum(stats.data.traceCount)}
          hint={`${fmtNum(stats.data.spanCount)} spans`}
        />
        <Metric
          label="Error rate"
          value={fmtPct(stats.data.errorRate)}
          hint={`${fmtNum(stats.data.errorTraceCount)} failed traces`}
        />
        <Metric
          label="p50 latency"
          value={fmtMs(stats.data.p50LatencyMs)}
          hint={`p95 ${fmtMs(stats.data.p95LatencyMs)}`}
        />
        <Metric
          label="Spend"
          value={fmtUsd(stats.data.totalCostUsd)}
          hint={`${fmtNum(stats.data.totalTokens)} tokens`}
        />
        <Metric
          label="Latest eval"
          value={latestRun ? fmtPct(latestRun.summary.passRate) : '—'}
          hint={
            latestRun
              ? `${latestRun.summary.passed}/${latestRun.summary.total} cases passed`
              : 'no runs yet'
          }
        />
      </div>

      <div className="two-col" style={{ marginBottom: 30 }}>
        <section className="card">
          <h2>Model usage</h2>
          <ModelTable models={stats.data.models} />
        </section>
        <section className="card">
          <h2>Quality signals</h2>
          <ScoreTable scores={stats.data.scores} />
        </section>
      </div>

      <section className="card" style={{ marginBottom: 30 }}>
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'baseline' }}>
          <h2>Recent traces</h2>
          <Link href="/traces" className="muted" style={{ fontSize: 13 }}>
            View all →
          </Link>
        </div>
        {traces.data.length === 0 ? (
          <EmptyState title="No traces yet">
            Send your first trace with <code>@tracelab/sdk</code> — see the quickstart in the
            README.
          </EmptyState>
        ) : (
          <table>
            <thead>
              <tr>
                <th>Trace</th>
                <th>Status</th>
                <th>Spans</th>
                <th>Latency</th>
                <th>Cost</th>
                <th>Model</th>
                <th>When</th>
              </tr>
            </thead>
            <tbody>
              {traces.data.slice(0, 6).map((trace) => (
                <tr key={trace.id}>
                  <td>
                    <Link href={`/traces/${trace.id}`}>{trace.name}</Link>
                    <div className="mono muted" style={{ fontSize: 11.5 }}>
                      {trace.id}
                    </div>
                  </td>
                  <td>
                    <StatusPill status={trace.status} />
                  </td>
                  <td className="mono">{trace.spanCount}</td>
                  <td className="mono">{fmtMs(trace.durationMs)}</td>
                  <td className="mono">{fmtUsd(trace.totalCostUsd)}</td>
                  <td className="mono muted">{trace.models[0] ?? '—'}</td>
                  <td className="muted">{fmtRelative(trace.timestamp)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </section>

      <section className="card">
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'baseline' }}>
          <h2>Evaluations</h2>
          <Link href="/evals" className="muted" style={{ fontSize: 13 }}>
            View all →
          </Link>
        </div>
        {runs.data.length === 0 ? (
          <EmptyState title="No eval runs yet">
            Run <code>runEval()</code> from <code>@tracelab/evaluators</code> to score a dataset.
          </EmptyState>
        ) : (
          <table>
            <thead>
              <tr>
                <th>Run</th>
                <th>Pass rate</th>
                <th>Cases</th>
                <th>Mean score</th>
                <th>p95</th>
                <th>Cost</th>
                <th>Started</th>
              </tr>
            </thead>
            <tbody>
              {runs.data.slice(0, 4).map((run) => (
                <tr key={run.id}>
                  <td>
                    {run.name}
                    <div className="mono muted" style={{ fontSize: 11.5 }}>
                      {run.id}
                    </div>
                  </td>
                  <td>
                    <PassRate value={run.summary.passRate} />
                  </td>
                  <td className="mono muted">
                    {run.summary.passed}/{run.summary.total}
                  </td>
                  <td className="mono">{run.summary.avgScore.toFixed(3)}</td>
                  <td className="mono">{fmtMs(run.summary.p95LatencyMs)}</td>
                  <td className="mono">{fmtUsd(run.summary.totalCostUsd)}</td>
                  <td className="muted">{fmtRelative(run.startedAt)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </section>
    </main>
  );
}
