import Link from 'next/link';

import { Badge } from '@/components/ui/badge';
import { Input } from '@/components/ui/input';
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table';
import { getTraces } from '@/lib/api';
import { fmtMs, fmtRelative, fmtUsd } from '@/lib/format';

export const dynamic = 'force-dynamic';

export default async function TracesPage({
  searchParams,
}: {
  searchParams: Promise<{ search?: string; status?: string; tags?: string }>;
}) {
  const params = await searchParams;
  const search = params.search?.trim() || undefined;
  const status = params.status === 'error' || params.status === 'ok' ? params.status : undefined;
  const tags = params.tags?.trim() || undefined;

  const { data, demo } = await getTraces({ search, status, tags });

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold tracking-tight">Traces</h1>
          <p className="text-sm text-muted-foreground">
            {data.length} trace{data.length === 1 ? '' : 's'}
            {demo ? ' · demo data' : ''}
          </p>
        </div>
        <form className="flex flex-wrap items-center gap-2" action="/traces">
          <Input
            name="search"
            defaultValue={search}
            placeholder="Search name or id"
            className="w-56"
          />
          <Input
            name="tags"
            defaultValue={tags}
            placeholder="tags (comma separated)"
            className="w-52"
          />
          <select
            name="status"
            defaultValue={status ?? ''}
            className="h-9 rounded-md border border-border bg-transparent px-2 text-sm"
          >
            <option value="">any status</option>
            <option value="ok">ok</option>
            <option value="error">error</option>
          </select>
          <button
            type="submit"
            className="h-9 rounded-md bg-primary px-3 text-sm font-medium text-primary-foreground hover:opacity-90"
          >
            Filter
          </button>
        </form>
      </div>

      <div className="rounded-lg border border-border bg-card">
        {data.length === 0 ? (
          <p className="px-4 py-12 text-center text-sm text-muted-foreground">
            No traces match. Send one with the Python SDK, or clear the filters.
          </p>
        ) : (
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Trace</TableHead>
                <TableHead>Tags</TableHead>
                <TableHead>Models</TableHead>
                <TableHead className="text-right">Spans</TableHead>
                <TableHead className="text-right">Duration</TableHead>
                <TableHead className="text-right">Cost</TableHead>
                <TableHead className="text-right">Started</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {data.map((trace) => (
                <TableRow key={trace.id}>
                  <TableCell>
                    <Link href={`/traces/${trace.id}`} className="group flex items-center gap-2">
                      <Badge variant={trace.status === 'error' ? 'destructive' : 'success'}>
                        {trace.status}
                      </Badge>
                      <span className="font-medium group-hover:text-primary">{trace.name}</span>
                    </Link>
                    <div className="mt-0.5 font-mono text-[11px] text-muted-foreground">
                      {trace.id}
                    </div>
                  </TableCell>
                  <TableCell>
                    <div className="flex flex-wrap gap-1">
                      {trace.tags.length === 0 ? (
                        <span className="text-xs text-muted-foreground">—</span>
                      ) : (
                        trace.tags.map((tag) => (
                          <Badge key={tag} variant="outline">
                            {tag}
                          </Badge>
                        ))
                      )}
                    </div>
                  </TableCell>
                  <TableCell className="font-mono text-[11px] text-muted-foreground">
                    {trace.models.join(', ') || '—'}
                  </TableCell>
                  <TableCell className="text-right tabular-nums">{trace.spanCount}</TableCell>
                  <TableCell className="text-right tabular-nums">
                    {fmtMs(trace.durationMs)}
                  </TableCell>
                  <TableCell className="text-right tabular-nums">
                    {fmtUsd(trace.totalCostUsd)}
                  </TableCell>
                  <TableCell className="whitespace-nowrap text-right text-xs text-muted-foreground">
                    {fmtRelative(trace.timestamp)}
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}
      </div>
    </div>
  );
}
