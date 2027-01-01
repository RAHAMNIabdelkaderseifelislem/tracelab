'use client';

/**
 * Retention (v0.8.0): keep-N-days windows for traces and runs, a dry run
 * that counts what *would* be deleted, and an apply that deletes — in that
 * order, on purpose. Saving windows never deletes anything by itself.
 *
 * Empty field = keep forever (null window). In a dry run, an explicit pair
 * of empty fields means "no window for either class in this pass", NOT
 * "use the stored policy" — what-if asks must not silently widen.
 */
import { useCallback, useEffect, useState } from 'react';

import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { Input } from '@/components/ui/input';
import { errorText, sessionCall } from '@/lib/session';

interface Policy {
  projectId: string;
  configured: boolean;
  tracesDays: number | null;
  runsDays: number | null;
  updatedBy: string | null;
  updatedAt: string | null;
}

type Plan = Record<string, number | null>;

function daysValue(text: string): number | null {
  const trimmed = text.trim();
  if (!trimmed) return null;
  const parsed = Number.parseInt(trimmed, 10);
  return Number.isFinite(parsed) && parsed > 0 ? parsed : null;
}

function CountsTable({ plan, title }: { plan: Plan; title: string }) {
  const rows = Object.entries(plan).filter(
    ([key, value]) => key !== 'tracesDays' && key !== 'runsDays' && typeof value === 'number',
  );
  const total = rows.reduce((sum, [, value]) => sum + (value as number), 0);
  return (
    <div className="rounded-md border border-border p-3">
      <p className="mb-2 text-sm font-medium">
        {title} <Badge variant="muted">{total} rows</Badge>
      </p>
      <dl className="grid grid-cols-2 gap-x-4 gap-y-1 text-sm sm:grid-cols-3">
        {rows.map(([key, value]) => (
          <div key={key} className="flex justify-between gap-2">
            <dt className="text-muted-foreground">{key}</dt>
            <dd className="font-mono">{value}</dd>
          </div>
        ))}
      </dl>
      <p className="mt-2 text-xs text-muted-foreground">
        Windows: traces {plan.tracesDays ?? '∞'}d · runs {plan.runsDays ?? '∞'}d. Audit events are
        never deleted by retention.
      </p>
    </div>
  );
}

export default function RetentionPage() {
  const [policy, setPolicy] = useState<Policy | null>(null);
  const [tracesText, setTracesText] = useState('');
  const [runsText, setRunsText] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [plan, setPlan] = useState<Plan | null>(null);
  const [applied, setApplied] = useState<Plan | null>(null);
  const [busy, setBusy] = useState(false);
  const [confirmingApply, setConfirmingApply] = useState(false);

  const load = useCallback(async () => {
    const result = await sessionCall<Policy>('GET', 'v1/retention/policy');
    if (!result.ok) {
      setError(errorText(result.error));
      return;
    }
    setPolicy(result.data);
    setTracesText(result.data.tracesDays === null ? '' : String(result.data.tracesDays));
    setRunsText(result.data.runsDays === null ? '' : String(result.data.runsDays));
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  async function save(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    const result = await sessionCall<Policy>('PUT', 'v1/retention/policy', {
      tracesDays: daysValue(tracesText),
      runsDays: daysValue(runsText),
    });
    setBusy(false);
    if (!result.ok) {
      setError(errorText(result.error));
      return;
    }
    setPolicy(result.data);
    setApplied(null);
  }

  async function dryRun() {
    setBusy(true);
    setError(null);
    setApplied(null);
    const result = await sessionCall<Plan>('POST', 'v1/retention/dry-run', {
      tracesDays: daysValue(tracesText),
      runsDays: daysValue(runsText),
    });
    setBusy(false);
    if (!result.ok) {
      setError(errorText(result.error));
      return;
    }
    setPlan(result.data);
  }

  async function apply() {
    setBusy(true);
    setError(null);
    const result = await sessionCall<Plan>('POST', 'v1/retention/apply');
    setBusy(false);
    setConfirmingApply(false);
    if (!result.ok) {
      setError(errorText(result.error));
      return;
    }
    setApplied(result.data);
    setPlan(null);
  }

  return (
    <div className="space-y-6">
      <Card>
        <CardHeader>
          <CardTitle>Retention policy</CardTitle>
          <CardDescription>
            How long traces and runs live in this project. Empty means keep forever. Saving a policy
            deletes nothing — deletion happens only when you apply, after a dry run has shown you
            the counts.
            {policy?.configured ? (
              <>
                {' '}
                Current policy updated {policy.updatedAt ?? '—'} by {policy.updatedBy ?? '—'}.
              </>
            ) : (
              ' No policy is set yet (everything is kept).'
            )}
          </CardDescription>
        </CardHeader>
        <CardContent>
          <form className="grid gap-3 sm:grid-cols-2" onSubmit={(event) => void save(event)}>
            <div className="space-y-1.5">
              <label htmlFor="traces-days" className="text-sm font-medium">
                Keep traces for (days)
              </label>
              <Input
                id="traces-days"
                inputMode="numeric"
                placeholder="forever"
                value={tracesText}
                onChange={(event) => setTracesText(event.target.value)}
              />
            </div>
            <div className="space-y-1.5">
              <label htmlFor="runs-days" className="text-sm font-medium">
                Keep runs for (days)
              </label>
              <Input
                id="runs-days"
                inputMode="numeric"
                placeholder="forever"
                value={runsText}
                onChange={(event) => setRunsText(event.target.value)}
              />
            </div>
            <div className="flex flex-wrap gap-2 sm:col-span-2">
              <Button type="submit" disabled={busy}>
                Save policy
              </Button>
              <Button type="button" variant="outline" disabled={busy} onClick={() => void dryRun()}>
                Dry run with these windows
              </Button>
            </div>
          </form>
          {error ? (
            <p className="mt-3 rounded-md border border-destructive/40 bg-destructive/10 px-3 py-2 text-sm">
              {error}
            </p>
          ) : null}
        </CardContent>
      </Card>

      {plan ? <CountsTable plan={plan} title="Dry run — would delete" /> : null}
      {applied ? <CountsTable plan={applied} title="Applied — deleted" /> : null}

      <Card>
        <CardHeader>
          <CardTitle>Apply the saved policy</CardTitle>
          <CardDescription>
            Deletes everything older than the saved windows, children first (spans before traces,
            scores before runs). Admin only, and the deletion itself is audit-logged. Run a dry run
            first — this page will not stop you, the button asks twice.
          </CardDescription>
        </CardHeader>
        <CardContent>
          {confirmingApply ? (
            <div className="flex flex-wrap items-center gap-2">
              <span className="text-sm">Delete everything outside the saved windows now?</span>
              <Button
                type="button"
                variant="destructive"
                disabled={busy}
                onClick={() => void apply()}
              >
                Yes, delete
              </Button>
              <Button
                type="button"
                variant="ghost"
                disabled={busy}
                onClick={() => setConfirmingApply(false)}
              >
                Cancel
              </Button>
            </div>
          ) : (
            <Button
              type="button"
              variant="destructive"
              disabled={busy}
              onClick={() => setConfirmingApply(true)}
            >
              Apply retention…
            </Button>
          )}
        </CardContent>
      </Card>
    </div>
  );
}
