import { getTrace } from '@/lib/api';
import { fmtMs, fmtRelative, fmtTime, fmtUsd, preview } from '@/lib/format';
import type { Span } from '@/lib/types';
import { notFound } from 'next/navigation';
import { BackLink, DemoBanner, ScoreBar, StatusPill } from '../../components';

export const dynamic = 'force-dynamic';

interface SpanNode extends Span {
  depth: number;
}

/**
 * Order spans as a tree: parents first, children directly beneath them, so the
 * waterfall reads top-to-bottom like a stack trace.
 */
function buildTree(spans: Span[]): SpanNode[] {
  const childrenOf = new Map<string | null, Span[]>();
  for (const span of spans) {
    const key = span.parentId ?? null;
    const list = childrenOf.get(key) ?? [];
    list.push(span);
    childrenOf.set(key, list);
  }
  for (const list of childrenOf.values()) {
    list.sort((a, b) => Date.parse(a.startTime) - Date.parse(b.startTime));
  }

  const out: SpanNode[] = [];
  const walk = (parentId: string | null, depth: number): void => {
    for (const span of childrenOf.get(parentId) ?? []) {
      out.push({ ...span, depth });
      walk(span.id, depth + 1);
    }
  };
  walk(null, 0);

  // Orphans (parentId pointing outside the payload) still deserve a row.
  const seen = new Set(out.map((span) => span.id));
  for (const span of spans) {
    if (!seen.has(span.id)) out.push({ ...span, depth: 0 });
  }
  return out;
}

export default async function TraceDetailPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  const result = await getTrace(id);
  if (!result.data) notFound();

  const { trace, scores } = result.data;
  const nodes = buildTree(trace.spans);

  const starts = trace.spans.map((span) => Date.parse(span.startTime)).filter(Number.isFinite);
  const ends = trace.spans
    .map((span) => Date.parse(span.endTime ?? span.startTime))
    .filter(Number.isFinite);
  const origin = starts.length > 0 ? Math.min(...starts) : Date.parse(trace.timestamp);
  const totalMs = Math.max(1, (ends.length > 0 ? Math.max(...ends) : origin) - origin);

  return (
    <main>
      <div style={{ marginBottom: 14 }}>
        <BackLink href="/traces" label="Back to traces" />
      </div>

      <h1>{trace.name}</h1>
      <p className="sub">
        <span className="mono">{trace.id}</span> · started {fmtTime(trace.timestamp)} (
        {fmtRelative(trace.timestamp)}){trace.environment ? ` · ${trace.environment}` : ''}
        {trace.release ? ` · ${trace.release}` : ''}
      </p>

      <DemoBanner show={result.demo} />

      <div className="grid">
        <div className="card">
          <div className="metric-label">Duration</div>
          <div className="metric-value">{fmtMs(totalMs)}</div>
        </div>
        <div className="card">
          <div className="metric-label">Spans</div>
          <div className="metric-value">{trace.spans.length}</div>
        </div>
        <div className="card">
          <div className="metric-label">Cost</div>
          <div className="metric-value">
            {fmtUsd(trace.spans.reduce((acc, span) => acc + (span.costUsd ?? 0), 0))}
          </div>
        </div>
        <div className="card">
          <div className="metric-label">Scores</div>
          <div className="metric-value">{scores.length}</div>
        </div>
      </div>

      <section className="card" style={{ marginBottom: 22 }}>
        <h2>Waterfall</h2>
        {nodes.map((node) => {
          const start = (Date.parse(node.startTime) - origin) / totalMs;
          const width = Math.max(0.01, (node.durationMs ?? 0) / totalMs);
          return (
            <div className="span-row" key={node.id}>
              <div className="span-head">
                <span style={{ paddingLeft: node.depth * 18 }}>
                  <span className="pill" style={{ marginRight: 8 }}>
                    {node.type}
                  </span>
                  <strong style={{ fontWeight: 550 }}>{node.name}</strong>
                </span>
                {node.model ? <span className="pill accent">{node.model}</span> : null}
                <StatusPill status={node.status === 'error' ? 'error' : 'ok'} />
                <span className="mono muted">{fmtMs(node.durationMs)}</span>
                {node.costUsd ? <span className="mono muted">{fmtUsd(node.costUsd)}</span> : null}
                {node.usage?.total ? (
                  <span className="mono muted">{node.usage.total.toLocaleString('en-US')} tok</span>
                ) : null}
              </div>
              <div className="track">
                <div
                  className={`bar ${node.status === 'error' ? 'error' : ''}`}
                  style={{ left: `${start * 100}%`, width: `${width * 100}%` }}
                />
              </div>
              {node.error ? (
                <div
                  className="mono"
                  style={{ color: 'var(--danger)', fontSize: 12, marginTop: 6 }}
                >
                  {node.error.type ? `${node.error.type}: ` : ''}
                  {node.error.message}
                </div>
              ) : null}
            </div>
          );
        })}
        {nodes.length === 0 ? <div className="muted">No spans recorded for this trace.</div> : null}
      </section>

      <div className="two-col" style={{ marginBottom: 22 }}>
        <section className="card">
          <h2>Input</h2>
          <pre className="payload">{preview(trace.input, 1200)}</pre>
        </section>
        <section className="card">
          <h2>Output</h2>
          <pre className="payload">{preview(trace.output, 1200)}</pre>
        </section>
      </div>

      <section className="card" style={{ marginBottom: 22 }}>
        <h2>Scores</h2>
        {scores.length === 0 ? (
          <div className="muted">
            No scores yet. Attach one with{' '}
            <code>
              client.score({'{'} traceId, name, value {'}'})
            </code>
            .
          </div>
        ) : (
          <table>
            <thead>
              <tr>
                <th>Metric</th>
                <th>Value</th>
                <th>Source</th>
                <th>Comment</th>
              </tr>
            </thead>
            <tbody>
              {scores.map((score) => (
                <tr key={score.id}>
                  <td className="mono">{score.name}</td>
                  <td>
                    <ScoreBar value={score.value} />
                  </td>
                  <td>
                    <span className="pill">{score.source}</span>
                  </td>
                  <td className="muted">{score.comment ?? '—'}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </section>

      {trace.metadata && Object.keys(trace.metadata).length > 0 ? (
        <section className="card">
          <h2>Metadata</h2>
          <pre className="payload">{preview(trace.metadata, 1200)}</pre>
        </section>
      ) : null}
    </main>
  );
}
