import Link from 'next/link';

import { Badge } from '@/components/ui/badge';
import { Card, CardHeader, CardTitle, CardValue } from '@/components/ui/card';
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table';
import { getStats, getTraces } from '@/lib/api';
import { fmtMs, fmtNum, fmtPct, fmtRelative, fmtUsd } from '@/lib/format';

export const dynamic = 'force-dynamic';

export default async function OverviewPage() {
  const [stats, traces] = await Promise.all([getStats(24), getTraces()]);
  const demo = stats.demo || traces.demo;

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold tracking-tight">Overview</h1>
          <p className="text-sm text-muted-foreground">
            Last {stats.data.windowHours} hours · project{' '}
            <span className="font-mono">{stats.data.projectId}</span>
          </p>
        </div>
        {demo ? (
          <Badge
            variant="muted"
            title="The API was unreachable, so this is the bundled sample data"
          >
            demo data
          </Badge>
        ) : null}
      </div>

      <section className="grid grid-cols-2 gap-3 lg:grid-cols-3 xl:grid-cols-6">
        <Stat title="Traces" value={fmtNum(stats.data.traceCount)} />
        <Stat title="Spans" value={fmtNum(stats.data.spanCount)} />
        <Stat
          title="Error rate"
          value={fmtPct(stats.data.errorRate)}
          hint={`${stats.data.errorTraceCount} traces`}
          tone={stats.data.errorTraceCount > 0 ? 'bad' : 'good'}
        />
        <Stat title="Cost" value={fmtUsd(stats.data.totalCostUsd)} />
        <Stat title="Tokens" value={fmtNum(stats.data.totalTokens)} />
        <Stat
          title="Latency p50 / p95"
          value={`${fmtMs(stats.data.p50LatencyMs)} / ${fmtMs(stats.data.p95LatencyMs)}`}
        />
      </section>

      <div className="grid gap-4 lg:grid-cols-2">
        <Panel title="Models" empty={stats.data.models.length === 0}>
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Model</TableHead>
                <TableHead className="text-right">Spans</TableHead>
                <TableHead className="text-right">Cost</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {stats.data.models.map((model) => (
                <TableRow key={model.model}>
                  <TableCell className="font-mono text-xs">{model.model}</TableCell>
                  <TableCell className="text-right tabular-nums">{fmtNum(model.count)}</TableCell>
                  <TableCell className="text-right tabular-nums">{fmtUsd(model.costUsd)}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </Panel>

        <Panel title="Scores" empty={stats.data.scores.length === 0}>
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Score</TableHead>
                <TableHead className="text-right">Count</TableHead>
                <TableHead className="text-right">Mean</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {stats.data.scores.map((score) => (
                <TableRow key={score.name}>
                  <TableCell className="font-mono text-xs">{score.name}</TableCell>
                  <TableCell className="text-right tabular-nums">{fmtNum(score.count)}</TableCell>
                  <TableCell className="text-right tabular-nums">{score.avg.toFixed(2)}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </Panel>
      </div>

      <Panel
        title="Recent traces"
        empty={traces.data.length === 0}
        action={
          <Link href="/traces" className="text-xs text-primary hover:underline">
            View all
          </Link>
        }
      >
        <TraceRows traces={traces.data.slice(0, 8)} />
      </Panel>
    </div>
  );
}

function Stat({
  title,
  value,
  hint,
  tone,
}: {
  title: string;
  value: string;
  hint?: string;
  tone?: 'good' | 'bad';
}) {
  return (
    <Card>
      <CardHeader className="pb-1">
        <CardTitle>{title}</CardTitle>
      </CardHeader>
      <div className="px-4 pb-4">
        <CardValue
          className={
            tone === 'bad' ? 'text-rose-300' : tone === 'good' ? 'text-emerald-300' : undefined
          }
        >
          {value}
        </CardValue>
        {hint ? <p className="mt-0.5 text-xs text-muted-foreground">{hint}</p> : null}
      </div>
    </Card>
  );
}

export function Panel({
  title,
  empty,
  action,
  children,
}: {
  title: string;
  empty: boolean;
  action?: React.ReactNode;
  children: React.ReactNode;
}) {
  return (
    <Card>
      <div className="flex items-center justify-between border-b border-border/60 px-4 py-3">
        <h2 className="text-sm font-medium">{title}</h2>
        {action}
      </div>
      {empty ? (
        <p className="px-4 py-8 text-center text-sm text-muted-foreground">
          Nothing here yet. Send a trace with the Python SDK and reload.
        </p>
      ) : (
        children
      )}
    </Card>
  );
}

export function TraceRows({
  traces,
}: {
  traces: Array<{
    id: string;
    name: string;
    timestamp: string;
    status: 'ok' | 'error';
    spanCount: number;
    durationMs: number;
    totalCostUsd: number;
    models: string[];
  }>;
}) {
  return (
    <Table>
      <TableHeader>
        <TableRow>
          <TableHead>Trace</TableHead>
          <TableHead>When</TableHead>
          <TableHead className="text-right">Spans</TableHead>
          <TableHead className="text-right">Duration</TableHead>
          <TableHead className="text-right">Cost</TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {traces.map((trace) => (
          <TableRow key={trace.id}>
            <TableCell>
              <Link href={`/traces/${trace.id}`} className="group flex items-center gap-2">
                <Badge variant={trace.status === 'error' ? 'destructive' : 'success'}>
                  {trace.status}
                </Badge>
                <span className="font-medium group-hover:text-primary">{trace.name}</span>
                <span className="hidden font-mono text-xs text-muted-foreground sm:inline">
                  {trace.id}
                </span>
              </Link>
            </TableCell>
            <TableCell className="whitespace-nowrap text-xs text-muted-foreground">
              {fmtRelative(trace.timestamp)}
            </TableCell>
            <TableCell className="text-right tabular-nums">{trace.spanCount}</TableCell>
            <TableCell className="text-right tabular-nums">{fmtMs(trace.durationMs)}</TableCell>
            <TableCell className="text-right tabular-nums">{fmtUsd(trace.totalCostUsd)}</TableCell>
          </TableRow>
        ))}
      </TableBody>
    </Table>
  );
}
