'use client';

/**
 * The trace waterfall and its span inspector.
 *
 * Server-rendered data, client-side selection: clicking a span opens its
 * stored input, output, attributes and error here. Everything shown is what
 * the API returned — values are as stored, which means server redaction
 * (when enabled) already replaced secrets at ingest; the inspector never
 * sees, and never claims to un-redact, the originals. Fields a span did not
 * record are shown as such rather than filled in.
 */
import { type ReactNode, useMemo, useState } from 'react';

import { Badge } from '@/components/ui/badge';
import { Card } from '@/components/ui/card';
import { Separator } from '@/components/ui/separator';
import { fmtMs, fmtNum, fmtTime, fmtUsd, preview } from '@/lib/format';
import type { Span } from '@/lib/types';

const TYPE_COLOR: Record<string, string> = {
  llm: 'bg-chart-1/80',
  tool: 'bg-chart-2/80',
  retriever: 'bg-chart-3/80',
  agent: 'bg-chart-4/80',
  chain: 'bg-chart-5/80',
  embedding: 'bg-chart-2/60',
  event: 'bg-muted-foreground/60',
  memory: 'bg-chart-3/60',
  guardrail: 'bg-rose-400/70',
  handoff: 'bg-chart-5/60',
};

function depthOf(span: Span, byId: Map<string, Span>): number {
  let depth = 0;
  let cursor: Span | undefined = span;
  const seen = new Set<string>();
  while (cursor?.parentId && !seen.has(cursor.parentId)) {
    seen.add(cursor.parentId);
    cursor = byId.get(cursor.parentId);
    if (cursor) depth += 1;
  }
  return depth;
}

export function Waterfall({
  spans,
  initialSpanId,
  traceTimestamp,
}: {
  spans: Span[];
  initialSpanId?: string | null;
  traceTimestamp: string;
}) {
  const byId = useMemo(() => new Map(spans.map((span) => [span.id, span])), [spans]);
  const [selectedId, setSelectedId] = useState<string | null>(
    initialSpanId && byId.has(initialSpanId) ? initialSpanId : null,
  );

  const { traceStart, total } = useMemo(() => {
    const starts = spans.map((s) => Date.parse(s.startTime)).filter(Number.isFinite);
    const ends = spans.map((s) => Date.parse(s.endTime ?? s.startTime)).filter(Number.isFinite);
    const start = starts.length > 0 ? Math.min(...starts) : Date.parse(traceTimestamp);
    const end = ends.length > 0 ? Math.max(...ends) : start;
    return { traceStart: start, total: Math.max(1, end - start) };
  }, [spans, traceTimestamp]);

  const selected = selectedId ? (byId.get(selectedId) ?? null) : null;

  if (spans.length === 0) {
    return (
      <Card className="p-8 text-center">
        <p className="text-sm text-muted-foreground">
          This trace has no spans — the call was not instrumented, so there is no waterfall to draw
          and the case stays at level L0.
        </p>
      </Card>
    );
  }

  return (
    <div className="grid items-start gap-4 lg:grid-cols-[minmax(0,1fr)_400px]">
      <Card className="overflow-hidden">
        <div className="flex items-center justify-between border-b border-border/60 px-4 py-3">
          <h2 className="text-sm font-medium">Waterfall</h2>
          <span className="font-mono text-xs text-muted-foreground">0 → {fmtMs(total)}</span>
        </div>
        <ol className="divide-y divide-border/40">
          {spans.map((span) => {
            const start = Date.parse(span.startTime);
            const end = Date.parse(span.endTime ?? span.startTime);
            const left = Math.max(0, ((start - traceStart) / total) * 100);
            const width = Math.min(100 - left, Math.max(0.6, ((end - start) / total) * 100));
            const depth = depthOf(span, byId);
            const isSelected = span.id === selectedId;
            return (
              <li key={span.id}>
                <button
                  type="button"
                  onClick={() => setSelectedId(isSelected ? null : span.id)}
                  aria-pressed={isSelected}
                  className={`block w-full px-4 py-2.5 text-left transition-colors hover:bg-muted/50 ${
                    isSelected ? 'bg-muted/70 shadow-[inset_2px_0_0_0_var(--primary)]' : ''
                  }`}
                >
                  <div className="flex items-baseline justify-between gap-3">
                    <div
                      className="flex min-w-0 items-center gap-2"
                      style={{ paddingLeft: `${depth * 14}px` }}
                    >
                      <span
                        className={
                          span.status === 'error'
                            ? 'size-1.5 shrink-0 rounded-full bg-rose-400'
                            : 'size-1.5 shrink-0 rounded-full bg-emerald-400'
                        }
                        aria-hidden
                      />
                      <span className="truncate text-sm font-medium">{span.name}</span>
                      <Badge variant="muted">{span.type}</Badge>
                      {span.model ? (
                        <span className="hidden font-mono text-[11px] text-muted-foreground sm:inline">
                          {span.model}
                        </span>
                      ) : null}
                    </div>
                    <span className="shrink-0 font-mono text-xs text-muted-foreground">
                      {fmtMs(end - start)}
                      {span.costUsd ? ` · ${fmtUsd(span.costUsd)}` : ''}
                    </span>
                  </div>
                  <div className="mt-1.5 h-2 w-full rounded-full bg-muted/60">
                    <div
                      className={`h-2 rounded-full ${
                        span.status === 'error'
                          ? 'bg-rose-400/80'
                          : (TYPE_COLOR[span.type] ?? 'bg-primary/70')
                      }`}
                      style={{ marginLeft: `${left}%`, width: `${width}%` }}
                      title={`${span.name} · ${fmtMs(end - start)} at +${fmtMs(start - traceStart)}`}
                    />
                  </div>
                </button>
              </li>
            );
          })}
        </ol>
      </Card>

      <SpanInspector span={selected} byId={byId} traceStart={traceStart} />
    </div>
  );
}

function SpanInspector({
  span,
  byId,
  traceStart,
}: {
  span: Span | null;
  byId: Map<string, Span>;
  traceStart: number;
}) {
  if (!span) {
    return (
      <Card className="p-6 lg:sticky lg:top-4">
        <h2 className="text-sm font-medium">Span inspector</h2>
        <p className="mt-2 text-sm text-muted-foreground">
          Select a span to see its stored input, output, attributes and error.
        </p>
      </Card>
    );
  }

  const start = Date.parse(span.startTime);
  const end = Date.parse(span.endTime ?? span.startTime);
  const parent = span.parentId ? byId.get(span.parentId) : undefined;
  const attributes = span.attributes ? Object.entries(span.attributes) : [];

  return (
    <Card className="overflow-hidden lg:sticky lg:top-4">
      <div className="border-b border-border/60 px-4 py-3">
        <div className="flex flex-wrap items-center gap-2">
          <h2 className="truncate text-sm font-semibold">{span.name}</h2>
          <Badge variant="muted">{span.type}</Badge>
          <Badge variant={span.status === 'error' ? 'destructive' : 'success'}>{span.status}</Badge>
        </div>
        <p className="mt-1 font-mono text-[11px] text-muted-foreground">id {span.id}</p>
      </div>

      <div className="max-h-[70vh] space-y-4 overflow-auto p-4">
        <dl className="grid grid-cols-2 gap-x-4 gap-y-2 text-xs">
          <Fact label="Component">
            {span.componentId ?? <Absent>not declared by this span</Absent>}
          </Fact>
          <Fact label="Parent">{parent ? parent.name : <Absent>trace root</Absent>}</Fact>
          <Fact label="Offset">+{fmtMs(start - traceStart)}</Fact>
          <Fact label="Duration">{fmtMs(end - start)}</Fact>
          <Fact label="Started">{fmtTime(span.startTime)}</Fact>
          <Fact label="Model">{span.model ?? <Absent>not recorded</Absent>}</Fact>
          {span.provider ? <Fact label="Provider">{span.provider}</Fact> : null}
          {span.usage ? (
            <>
              <Fact label="Tokens in">{fmtNum(span.usage.input ?? 0)}</Fact>
              <Fact label="Tokens out">{fmtNum(span.usage.output ?? 0)}</Fact>
            </>
          ) : null}
          {span.costUsd !== null && span.costUsd !== undefined ? (
            <Fact label="Cost">{fmtUsd(span.costUsd)}</Fact>
          ) : null}
        </dl>

        {span.error ? (
          <>
            <Separator />
            <div>
              <p className="mb-1 text-[11px] uppercase tracking-wide text-muted-foreground">
                Error
              </p>
              <p className="rounded border border-rose-500/30 bg-rose-500/10 px-2 py-1 font-mono text-[11px] text-rose-200">
                {span.error.type ? `${span.error.type}: ` : ''}
                {span.error.message}
              </p>
            </div>
          </>
        ) : null}

        <Separator />
        <PayloadBlock label="Input" value={span.input} />
        <Separator />
        <PayloadBlock label="Output" value={span.output} />
        <p className="text-[11px] leading-relaxed text-muted-foreground">
          Shown as stored. When server redaction is enabled, secret-looking values were replaced at
          ingest — this view never has access to the originals.
        </p>

        <Separator />
        <div>
          <p className="mb-1 text-[11px] uppercase tracking-wide text-muted-foreground">
            Attributes{attributes.length > 0 ? ` (${attributes.length})` : ''}
          </p>
          {attributes.length === 0 ? (
            <p className="text-xs text-muted-foreground">No attributes recorded on this span.</p>
          ) : (
            <dl className="divide-y divide-border/40 rounded-md border border-border/60">
              {attributes.map(([key, value]) => (
                <div
                  key={key}
                  className="grid grid-cols-[minmax(0,2fr)_minmax(0,3fr)] gap-2 px-2 py-1.5"
                >
                  <dt className="truncate font-mono text-[11px] text-muted-foreground" title={key}>
                    {key}
                  </dt>
                  <dd className="break-all font-mono text-[11px]">{preview(value, 160)}</dd>
                </div>
              ))}
            </dl>
          )}
          {span.attributesMeta ? (
            <p className="mt-2 font-mono text-[11px] text-muted-foreground">
              {preview(span.attributesMeta, 220)}
            </p>
          ) : null}
        </div>
      </div>
    </Card>
  );
}

function Fact({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="min-w-0">
      <dt className="text-[11px] uppercase tracking-wide text-muted-foreground">{label}</dt>
      <dd
        className="truncate text-xs text-foreground"
        title={typeof children === 'string' ? children : undefined}
      >
        {children}
      </dd>
    </div>
  );
}

function Absent({ children }: { children: ReactNode }) {
  return <span className="italic text-muted-foreground">{children}</span>;
}

function PayloadBlock({ label, value }: { label: string; value: unknown }) {
  return (
    <div>
      <p className="mb-1 text-[11px] uppercase tracking-wide text-muted-foreground">{label}</p>
      {value === undefined || value === null ? (
        <p className="text-xs italic text-muted-foreground">not recorded</p>
      ) : (
        <pre className="max-h-52 overflow-auto rounded-md border border-border/60 bg-muted/40 p-2 font-mono text-[11px] leading-relaxed">
          {preview(value, 4000)}
        </pre>
      )}
    </div>
  );
}
