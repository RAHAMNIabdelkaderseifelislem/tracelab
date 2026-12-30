import Link from 'next/link';

import { Badge } from '@/components/ui/badge';
import { Card } from '@/components/ui/card';
import { Separator } from '@/components/ui/separator';
import { getTrace } from '@/lib/api';
import { fmtMs, fmtNum, fmtTime, fmtUsd } from '@/lib/format';
import { Waterfall } from './Waterfall';

export const dynamic = 'force-dynamic';

export default async function TraceDetailPage({
  params,
  searchParams,
}: {
  params: Promise<{ id: string }>;
  searchParams: Promise<{ span?: string }>;
}) {
  const { id } = await params;
  const { span: initialSpanId } = await searchParams;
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

      <Waterfall
        spans={trace.spans}
        traceTimestamp={trace.timestamp}
        initialSpanId={initialSpanId ?? null}
      />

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
