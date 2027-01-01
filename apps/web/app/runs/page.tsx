import Link from 'next/link';

import { Badge } from '@/components/ui/badge';
import { Card } from '@/components/ui/card';
import { getRuns } from '@/lib/api';
import { fmtTime, fmtUsd } from '@/lib/format';
import type { EvidenceLevel } from '@/lib/types';

export const dynamic = 'force-dynamic';

const LEVEL_VARIANT: Record<EvidenceLevel, 'success' | 'default' | 'muted'> = {
  L2: 'success',
  L1: 'default',
  L0: 'muted',
};

export default async function RunsPage() {
  const { data: runs, demo } = await getRuns();

  return (
    <div className="space-y-4">
      <div className="flex items-start justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold tracking-tight">Runs</h1>
          <p className="mt-1 text-sm text-muted-foreground">
            Target evaluations with their evidence level and architecture report.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <Link
            href="/runs/compare"
            className="rounded-md border border-border px-3 py-1.5 text-sm hover:bg-accent"
          >
            Compare runs
          </Link>
          {demo ? <Badge variant="muted">demo mode — no API configured</Badge> : null}
        </div>
      </div>

      {runs.length === 0 ? (
        <Card className="p-8 text-center">
          <p className="text-sm text-muted-foreground">
            {demo
              ? 'Configure TRACELAB_API_URL to list real runs — none are fabricated here.'
              : 'No runs yet. POST /v1/runs creates one.'}
          </p>
        </Card>
      ) : (
        <Card className="overflow-hidden">
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead>
                <tr className="border-b border-border/60 text-left text-[11px] uppercase tracking-wide text-muted-foreground">
                  <th className="px-4 py-2 font-medium">Run</th>
                  <th className="px-4 py-2 font-medium">Status</th>
                  <th className="px-4 py-2 font-medium">Level</th>
                  <th className="px-4 py-2 font-medium">Cases</th>
                  <th className="px-4 py-2 font-medium">Cost</th>
                  <th className="px-4 py-2 font-medium">Created</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border/40">
                {runs.map((run) => (
                  <tr key={run.id}>
                    <td className="px-4 py-2.5 font-mono text-xs">
                      <Link href={`/runs/${run.id}`} className="text-primary hover:underline">
                        {run.id}
                      </Link>
                    </td>
                    <td className="px-4 py-2.5">{run.status}</td>
                    <td className="px-4 py-2.5">
                      <Badge variant={LEVEL_VARIANT[run.level] ?? 'muted'}>{run.level}</Badge>
                    </td>
                    <td className="px-4 py-2.5 tabular-nums">
                      {run.completedCases}/{run.totalCases}
                    </td>
                    <td className="px-4 py-2.5 font-mono text-xs tabular-nums">
                      {fmtUsd(run.totalCostUsd)}
                    </td>
                    <td className="px-4 py-2.5 font-mono text-xs text-muted-foreground">
                      {fmtTime(run.createdAt)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Card>
      )}
    </div>
  );
}
