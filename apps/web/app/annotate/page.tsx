import { AnnotationQueue } from '@/components/AnnotationQueue';
import { Badge } from '@/components/ui/badge';
import { Card } from '@/components/ui/card';
import { getRunCases, getRunLabels, getRuns } from '@/lib/api';

function fmtTimeShort(iso: string | null): string {
  return iso ? iso.slice(0, 16).replace('T', ' ') : '';
}

export const dynamic = 'force-dynamic';

/**
 * Human annotation queue (#9): pick a run, then work its cases with
 * tag/score filters. Writes go through the proxy's existing labels path;
 * nothing here reloads the page.
 */
export default async function AnnotatePage({
  searchParams,
}: {
  searchParams: Promise<{ run?: string }>;
}) {
  const params = await searchParams;
  const { data: runs, demo } = await getRuns(30);
  const runId = params.run ?? runs[0]?.id ?? '';

  let cases: Awaited<ReturnType<typeof getRunCases>> = [];
  let labels: Awaited<ReturnType<typeof getRunLabels>> = [];
  if (runId) {
    [cases, labels] = await Promise.all([getRunCases(runId), getRunLabels(runId)]);
  }

  return (
    <div className="space-y-4">
      <div className="flex items-start justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold tracking-tight">Annotate</h1>
          <p className="mt-1 text-sm text-muted-foreground">
            Human labels for a run&apos;s cases, written as source:&apos;human&apos; scores through
            the calibration endpoint. Keyboard-first: j/k move, s saves.
          </p>
        </div>
        {demo ? <Badge variant="muted">demo mode — no API configured</Badge> : null}
      </div>

      <Card className="p-4">
        <form method="get" className="flex flex-wrap items-end gap-3">
          <label className="flex flex-col gap-1 text-xs text-muted-foreground">
            Run
            <select
              name="run"
              defaultValue={runId}
              className="rounded-md border border-border bg-background px-2 py-1.5 text-sm text-foreground"
            >
              {runs.map((r) => (
                <option key={r.id} value={r.id}>
                  {r.id} · {r.status} · {fmtTimeShort(r.createdAt)}
                </option>
              ))}
            </select>
          </label>
          <button
            type="submit"
            className="rounded-md bg-primary px-3 py-1.5 text-sm font-medium text-primary-foreground"
          >
            Open queue
          </button>
        </form>
      </Card>

      {runId ? (
        <AnnotationQueue runId={runId} initialCases={cases} initialLabels={labels} />
      ) : (
        <Card className="p-8 text-center">
          <p className="text-sm text-muted-foreground">
            No runs yet — annotate a run&apos;s cases once it exists.
          </p>
        </Card>
      )}
    </div>
  );
}
