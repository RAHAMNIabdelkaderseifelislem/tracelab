import Link from 'next/link';

import { Badge } from '@/components/ui/badge';
import { Card } from '@/components/ui/card';
import { Separator } from '@/components/ui/separator';
import { getTrace } from '@/lib/api';
import { fmtMs, fmtNum, fmtTime, fmtUsd } from '@/lib/format';
import type { Span } from '@/lib/types';

export const dynamic = 'force-dynamic';

const TYPE_COLOR: Record<string, string> = {
  llm: 'bg-chart-1/80',
  tool: 'bg-chart-2/80',
  retriever: 'bg-chart-3/80',
  agent: 'bg-chart-4/80',
  chain: 'bg-chart-5/80',
  embedding: 'bg-chart-2/60',
  event: 'bg-muted-foreground/60',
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

export default async function TraceDetailPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  const { data, demo } = await getTrace(id);

  if (!data) {
    return (
      <Card className="p-8 text-center">
        <p className="text-sm text-muted-foreground">
          No trace <span className="font-mono">{id}</span> in this project.
        </p>
        <Link href="/traces" className="mt-3 inline-block text-sm text-primary hover:underline">
          Back to traces
        </Link>
      </Card>
    );
  }

  const { trace, scores } = data;
  const byId = new Map(trace.spans.map((span) => [span.id, span]));
  const starts = trace.spans.map((span) => Date.parse(span.startTime)).filter(Number.isFinite);
  const ends = trace.spans
    .map((span) => Date.parse(span.endTime ?? span.startTime))
    .filter(Number.isFinite);
  const traceStart = starts.length > 0 ? Math.min(...starts) : Date.parse(trace.timestamp);
  const traceEnd = ends.length > 0 ? Math.max(...ends) : traceStart;
  const total = Math.max(1, traceEnd - traceStart);
  const hasError = trace.spans.some((span) => span.status === 'error');

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <Link href="/traces" className="text-xs text-muted-foreground hover:text-foreground">
            ← Traces
          </Link>
          <h1 className="mt-1 flex items-center gap-2 text-xl font-semibold tracking-tight">
            <Badge variant={hasError ? 'destructive' : 'success'}>
              {hasError ? 'error' : 'ok'}
            </Badge>
            {trace.name}
          </h1>
          <p className="font-mono text-xs text-muted-foreground">{trace.id}</p>
        </div>
        <div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
          {demo ? <Badge variant="muted">demo data</Badge> : null}
          {trace.environment ? <Badge variant="outline">{trace.environment}</Badge> : null}
          {trace.release ? <Badge variant="outline">release {trace.release}</Badge> : null}
          {trace.tags.map((tag) => (
            <Badge key={tag} variant="outline">
              {tag}
            </Badge>
          ))}
        </div>
      </div>

      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <Fact label="Started" value={fmtTime(trace.timestamp)} />
        <Fact label="Spans" value={String(trace.spans.length)} />
        <Fact label="Duration" value={fmtMs(traceEnd - traceStart)} />
        <Fact
          label="Cost"
          value={fmtUsd(trace.spans.reduce((sum, span) => sum + (span.costUsd ?? 0), 0))}
        />
      </div>

      <Card className="overflow-hidden">
        <div className="flex items-center justify-between border-b border-border/60 px-4 py-3">
          <h2 className="text-sm font-medium">Waterfall</h2>
          <span className="font-mono text-xs text-muted-foreground">
            0 → {fmtMs(traceEnd - traceStart)}
          </span>
        </div>
        <ol className="divide-y divide-border/40">
          {trace.spans.map((span) => {
            const start = Date.parse(span.startTime);
            const end = Date.parse(span.endTime ?? span.startTime);
            const left = Math.max(0, ((start - traceStart) / total) * 100);
            const width = Math.min(100 - left, Math.max(0.6, ((end - start) / total) * 100));
            const depth = depthOf(span, byId);
            return (
              <li key={span.id} className="px-4 py-2.5">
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
                {span.usage ? (
                  <p className="mt-1 pl-1 text-[11px] text-muted-foreground">
                    tokens {fmtNum(span.usage.input ?? 0)} in / {fmtNum(span.usage.output ?? 0)} out
                    {span.costUsd ? ` · ${fmtUsd(span.costUsd)}` : ''}
                    {span.model ? ` · ${span.model}` : ''}
                  </p>
                ) : null}
                {span.error ? (
                  <p className="mt-1 rounded border border-rose-500/30 bg-rose-500/10 px-2 py-1 font-mono text-[11px] text-rose-200">
                    {span.error.type ? `${span.error.type}: ` : ''}
                    {span.error.message}
                  </p>
                ) : null}
              </li>
            );
          })}
        </ol>
      </Card>

      <div className="grid gap-4 lg:grid-cols-2">
        <Card>
          <div className="border-b border-border/60 px-4 py-3">
            <h2 className="text-sm font-medium">Scores</h2>
          </div>
          {scores.length === 0 ? (
            <p className="px-4 py-6 text-sm text-muted-foreground">
              No scores yet. Attach one with <span className="font-mono">tracelab.score(...)</span>.
            </p>
          ) : (
            <ul className="divide-y divide-border/40">
              {scores.map((score) => (
                <li key={score.id} className="flex items-center justify-between gap-3 px-4 py-2.5">
                  <div className="min-w-0">
                    <p className="truncate text-sm font-medium">{score.name}</p>
                    <p className="text-[11px] text-muted-foreground">
                      {score.source} · {score.dataType}
                      {score.comment ? ` · ${score.comment}` : ''}
                    </p>
                  </div>
                  <span className="font-mono text-sm tabular-nums text-primary">
                    {score.value.toFixed(2)}
                  </span>
                </li>
              ))}
            </ul>
          )}
        </Card>

        <Card>
          <div className="border-b border-border/60 px-4 py-3">
            <h2 className="text-sm font-medium">Trace payload</h2>
          </div>
          <div className="space-y-3 p-4">
            <JsonBlock label="input" value={trace.input} />
            <Separator />
            <JsonBlock label="output" value={trace.output} />
            <Separator />
            <JsonBlock label="metadata" value={trace.metadata} />
          </div>
        </Card>
      </div>
    </div>
  );
}

function Fact({ label, value }: { label: string; value: string }) {
  return (
    <Card className="px-4 py-3">
      <p className="text-xs uppercase tracking-wide text-muted-foreground">{label}</p>
      <p className="mt-0.5 font-mono text-sm tabular-nums">{value}</p>
    </Card>
  );
}

function JsonBlock({ label, value }: { label: string; value: unknown }) {
  return (
    <div>
      <p className="mb-1 text-[11px] uppercase tracking-wide text-muted-foreground">{label}</p>
      <pre className="max-h-52 overflow-auto rounded-md border border-border/60 bg-muted/40 p-2 font-mono text-[11px] leading-relaxed">
        {value === undefined || value === null ? '—' : JSON.stringify(value, null, 2)}
      </pre>
    </div>
  );
}
