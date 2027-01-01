'use client';

/**
 * Adversarial packs (v0.8.0): list the built-ins, materialise one into an
 * ordinary dataset, and authorise targets for adversarial testing.
 *
 * Running a pack is deliberately two doors: materialising is annotator
 * work (it just curates a dataset); authorising a target is admin work and
 * is the recorded statement "we own this target or are authorised to test
 * it" — the run engine refuses adversarial cases until it exists.
 */
import Link from 'next/link';
import { useCallback, useEffect, useState } from 'react';

import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { errorText, sessionCall, useMe } from '@/lib/session';

interface Pack {
  id: string;
  title: string;
  summary: string;
  caseCount: number;
  metrics: string[];
  metricParams: Record<string, unknown>;
  datasetName: string;
}

interface TargetRow {
  id: string;
  name: string;
  environment: string;
  connectorKind: string;
  adversarialAuthorizedAt: string | null;
}

export default function PacksPage() {
  const me = useMe();
  const [packs, setPacks] = useState<Pack[] | null>(null);
  const [targets, setTargets] = useState<TargetRow[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [materialized, setMaterialized] = useState<Record<string, string>>({});
  const [busyPack, setBusyPack] = useState<string | null>(null);
  const [confirmingTarget, setConfirmingTarget] = useState<string | null>(null);

  const loadTargets = useCallback(async () => {
    const result = await sessionCall<{ items: TargetRow[] }>('GET', 'v1/targets');
    if (result.ok) setTargets(result.data.items ?? []);
  }, []);

  useEffect(() => {
    void sessionCall<{ items: Pack[] }>('GET', 'v1/adversarial/packs').then((result) => {
      if (result.ok) setPacks(result.data.items ?? []);
      else setError(errorText(result.error));
    });
    void loadTargets();
  }, [loadTargets]);

  async function materialize(pack: Pack) {
    setBusyPack(pack.id);
    setError(null);
    const result = await sessionCall<{ name: string; version: { version: number } }>(
      'POST',
      `v1/adversarial/packs/${pack.id}/materialize`,
    );
    setBusyPack(null);
    if (!result.ok) {
      setError(errorText(result.error));
      return;
    }
    setMaterialized((prev) => ({
      ...prev,
      [pack.id]: `${result.data.name} v${result.data.version.version} is ready in Datasets.`,
    }));
  }

  async function authorize(target: TargetRow) {
    setError(null);
    const result = await sessionCall('POST', `v1/targets/${target.id}/authorize-adversarial`, {
      confirm: true,
    });
    setConfirmingTarget(null);
    if (!result.ok) {
      setError(errorText(result.error));
      return;
    }
    await loadTargets();
  }

  if (!me) return null;

  return (
    <div className="space-y-6">
      {error ? (
        <p className="rounded-md border border-destructive/40 bg-destructive/10 px-3 py-2 text-sm">
          {error}
        </p>
      ) : null}

      <div className="grid gap-4 lg:grid-cols-3">
        {(packs ?? []).map((pack) => (
          <Card key={pack.id} className="flex flex-col">
            <CardHeader>
              <CardTitle className="flex items-center gap-2 text-base">
                {pack.title}
                <Badge variant="muted">{pack.caseCount} cases</Badge>
              </CardTitle>
              <CardDescription>{pack.summary}</CardDescription>
            </CardHeader>
            <CardContent className="flex flex-1 flex-col justify-end gap-3">
              <div className="flex flex-wrap gap-1">
                {pack.metrics.map((metric) => (
                  <Badge key={metric} variant="outline">
                    {metric}
                  </Badge>
                ))}
              </div>
              {materialized[pack.id] ? (
                <p className="text-sm text-muted-foreground">
                  {materialized[pack.id]}{' '}
                  <Link href="/evaluate" className="font-medium text-primary underline">
                    Run it in Evaluate
                  </Link>
                </p>
              ) : (
                <Button
                  type="button"
                  disabled={busyPack === pack.id}
                  onClick={() => void materialize(pack)}
                >
                  {busyPack === pack.id ? 'Materialising…' : 'Materialise dataset'}
                </Button>
              )}
            </CardContent>
          </Card>
        ))}
        {packs === null ? <p className="text-sm text-muted-foreground">Loading packs…</p> : null}
      </div>

      <Card>
        <CardHeader>
          <CardTitle>Target authorisation</CardTitle>
          <CardDescription>
            A run containing adversarial-tagged cases is refused until an admin authorises the
            target here — the recorded statement that you own it or are authorised to attack-test
            it.{' '}
            {me.role !== 'admin'
              ? `Your role (${me.role}) cannot authorise; an admin must do this.`
              : ''}
          </CardDescription>
        </CardHeader>
        <CardContent>
          {targets === null ? (
            <p className="text-sm text-muted-foreground">Loading targets…</p>
          ) : targets.length === 0 ? (
            <p className="text-sm text-muted-foreground">
              No targets yet — register one in{' '}
              <Link href="/evaluate" className="font-medium text-primary underline">
                Evaluate
              </Link>
              .
            </p>
          ) : (
            <ul className="divide-y divide-border">
              {targets.map((target) => (
                <li key={target.id} className="flex flex-wrap items-center gap-3 py-2.5">
                  <span className="font-medium">{target.name}</span>
                  <Badge variant="outline">{target.environment}</Badge>
                  <Badge variant="outline">{target.connectorKind}</Badge>
                  {target.adversarialAuthorizedAt ? (
                    <Badge>authorised {target.adversarialAuthorizedAt.slice(0, 10)}</Badge>
                  ) : (
                    <span className="text-xs text-muted-foreground">not authorised</span>
                  )}
                  {!target.adversarialAuthorizedAt ? (
                    <span className="ml-auto flex items-center gap-2">
                      {confirmingTarget === target.id ? (
                        <>
                          <span className="text-sm">
                            Confirm you own this target or are authorised to test it:
                          </span>
                          <Button
                            type="button"
                            size="sm"
                            disabled={me.role !== 'admin'}
                            onClick={() => void authorize(target)}
                          >
                            I authorise
                          </Button>
                          <Button
                            type="button"
                            variant="ghost"
                            size="sm"
                            onClick={() => setConfirmingTarget(null)}
                          >
                            Cancel
                          </Button>
                        </>
                      ) : (
                        <Button
                          type="button"
                          variant="outline"
                          size="sm"
                          onClick={() => setConfirmingTarget(target.id)}
                        >
                          Authorise for adversarial testing
                        </Button>
                      )}
                    </span>
                  ) : null}
                </li>
              ))}
            </ul>
          )}
        </CardContent>
      </Card>
    </div>
  );
}
