import { fmtNum, fmtPct } from '@/lib/format';
import Link from 'next/link';

export function DemoBanner({ show }: { show: boolean }) {
  if (!show) return null;
  return (
    <div className="banner">
      <span className="pill">demo data</span>
      <span>
        No TraceLab API is reachable from this deployment, so the dashboard is showing a sample
        project. Point <code>TRACELAB_API_URL</code> at your API to see live telemetry.
      </span>
    </div>
  );
}

export function Metric({
  label,
  value,
  hint,
}: {
  label: string;
  value: string;
  hint?: string;
}) {
  return (
    <div className="card">
      <div className="metric-label">{label}</div>
      <div className="metric-value">{value}</div>
      {hint ? <div className="metric-hint">{hint}</div> : null}
    </div>
  );
}

export function StatusPill({
  status,
}: { status: 'ok' | 'error' | 'running' | 'completed' | 'failed' }) {
  const cls =
    status === 'error' || status === 'failed'
      ? 'error'
      : status === 'ok' || status === 'completed'
        ? 'ok'
        : '';
  return <span className={`pill ${cls}`}>{status}</span>;
}

export function ScoreBar({ value }: { value: number }) {
  const pct = Math.max(0, Math.min(1, value)) * 100;
  return (
    <span style={{ display: 'inline-flex', alignItems: 'center', gap: 8, minWidth: 120 }}>
      <span
        style={{
          display: 'inline-block',
          width: 70,
          height: 6,
          borderRadius: 999,
          background: 'rgba(35,43,61,0.9)',
          overflow: 'hidden',
        }}
      >
        <span
          style={{
            display: 'block',
            width: `${pct}%`,
            height: '100%',
            background: pct >= 80 ? 'var(--ok)' : pct >= 60 ? 'var(--warn)' : 'var(--danger)',
          }}
        />
      </span>
      <span className="mono muted">{value.toFixed(2)}</span>
    </span>
  );
}

export function EmptyState({ title, children }: { title: string; children?: React.ReactNode }) {
  return (
    <div className="empty">
      <strong style={{ color: 'var(--text)' }}>{title}</strong>
      <div style={{ marginTop: 6 }}>{children}</div>
    </div>
  );
}

export function ModelTable({
  models,
}: {
  models: Array<{ model: string; count: number; costUsd?: number }>;
}) {
  if (models.length === 0) return <EmptyState title="No model calls yet" />;
  const max = Math.max(...models.map((m) => m.count));
  return (
    <table>
      <thead>
        <tr>
          <th>Model</th>
          <th>Calls</th>
          <th>Share</th>
        </tr>
      </thead>
      <tbody>
        {models.map((model) => (
          <tr key={model.model}>
            <td className="mono">{model.model}</td>
            <td className="mono">{fmtNum(model.count)}</td>
            <td>
              <span
                style={{
                  display: 'inline-block',
                  width: `${Math.max(4, (model.count / max) * 100)}%`,
                  height: 6,
                  borderRadius: 999,
                  background: 'linear-gradient(90deg, var(--accent), var(--accent-2))',
                  maxWidth: 140,
                }}
              />
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

export function ScoreTable({
  scores,
}: { scores: Array<{ name: string; count: number; avg: number }> }) {
  if (scores.length === 0) return <EmptyState title="No scores recorded" />;
  return (
    <table>
      <thead>
        <tr>
          <th>Metric</th>
          <th>Avg</th>
          <th>Samples</th>
        </tr>
      </thead>
      <tbody>
        {scores.map((score) => (
          <tr key={score.name}>
            <td className="mono">{score.name}</td>
            <td>
              <ScoreBar value={score.avg} />
            </td>
            <td className="mono muted">{fmtNum(score.count)}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

export function PassRate({ value }: { value: number }) {
  const pct = Math.max(0, Math.min(1, value)) * 100;
  return (
    <span style={{ display: 'inline-flex', alignItems: 'center', gap: 8 }}>
      <span
        style={{
          display: 'inline-block',
          width: 60,
          height: 6,
          borderRadius: 999,
          background: 'rgba(35,43,61,0.9)',
          overflow: 'hidden',
        }}
      >
        <span
          style={{
            display: 'block',
            width: `${pct}%`,
            height: '100%',
            background: pct >= 95 ? 'var(--ok)' : pct >= 85 ? 'var(--warn)' : 'var(--danger)',
          }}
        />
      </span>
      <span className="mono">{fmtPct(value)}</span>
    </span>
  );
}

export function BackLink({ href, label }: { href: string; label: string }) {
  return (
    <Link href={href} className="muted" style={{ fontSize: 13 }}>
      ← {label}
    </Link>
  );
}
