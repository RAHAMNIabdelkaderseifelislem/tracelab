import { getTraces } from '@/lib/api';
import { fmtMs, fmtNum, fmtRelative, fmtUsd } from '@/lib/format';
import Link from 'next/link';
import { DemoBanner, EmptyState, StatusPill } from '../components';

export const dynamic = 'force-dynamic';

export default async function TracesPage({
  searchParams,
}: {
  searchParams: Promise<{ q?: string }>;
}) {
  const { q } = await searchParams;
  const { data: traces, demo } = await getTraces(q);

  return (
    <main>
      <h1>Traces</h1>
      <p className="sub">
        {traces.length} trace{traces.length === 1 ? '' : 's'}
        {q ? ` matching “${q}”` : ''}
      </p>

      <DemoBanner show={demo} />

      <form method="GET" style={{ display: 'flex', gap: 8, marginBottom: 20, flexWrap: 'wrap' }}>
        <input
          type="search"
          name="q"
          defaultValue={q ?? ''}
          placeholder="Search trace name or id…"
          aria-label="Search traces"
          style={{
            flex: '1 1 260px',
            background: 'var(--panel)',
            border: '1px solid var(--border)',
            borderRadius: 9,
            color: 'var(--text)',
            padding: '9px 12px',
            fontSize: 13.5,
          }}
        />
        <button
          type="submit"
          style={{
            background: 'var(--panel-2)',
            border: '1px solid var(--border)',
            color: 'var(--text)',
            borderRadius: 9,
            padding: '9px 16px',
            fontSize: 13.5,
            cursor: 'pointer',
          }}
        >
          Search
        </button>
        {q ? (
          <Link href="/traces" className="muted" style={{ alignSelf: 'center', fontSize: 13 }}>
            Clear
          </Link>
        ) : null}
      </form>

      {traces.length === 0 ? (
        <EmptyState title="No traces found">
          Instrument your application with <code>@tracelab/sdk</code> and traces will appear here.
        </EmptyState>
      ) : (
        <section className="card">
          <table>
            <thead>
              <tr>
                <th>Trace</th>
                <th>Status</th>
                <th>Spans</th>
                <th>Latency</th>
                <th>Tokens</th>
                <th>Cost</th>
                <th>Models</th>
                <th>Tags</th>
                <th>When</th>
              </tr>
            </thead>
            <tbody>
              {traces.map((trace) => (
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
                  <td className="mono muted">{fmtNum(trace.totalTokens)}</td>
                  <td className="mono">{fmtUsd(trace.totalCostUsd)}</td>
                  <td className="mono muted" style={{ fontSize: 11.5 }}>
                    {trace.models.join(', ') || '—'}
                  </td>
                  <td>
                    {trace.tags.slice(0, 2).map((tag) => (
                      <span key={tag} className="pill" style={{ marginRight: 4 }}>
                        {tag}
                      </span>
                    ))}
                  </td>
                  <td className="muted" style={{ whiteSpace: 'nowrap' }}>
                    {fmtRelative(trace.timestamp)}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </section>
      )}
    </main>
  );
}
