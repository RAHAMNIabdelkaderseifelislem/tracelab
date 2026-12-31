'use client';

/**
 * Failure diagnosis (v0.6.0): where and why each failed case failed — or the
 * honest statement that the evidence cannot say.
 *
 * The panel is fed by the server render (`GET /v1/runs/{id}/diagnosis`); its
 * actions (store a snapshot, attribute a case with the model, replay a case)
 * go through `/api/eval` like every other dashboard write — the browser never
 * holds the project key, and the proxy allow-list admits exactly these paths.
 *
 * Model findings are labelled as such and appear below the deterministic ones;
 * rejected model claims are shown, not hidden, because the rejection is the
 * evidence discipline working as intended.
 */
import { useState } from 'react';

import Link from 'next/link';

import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card } from '@/components/ui/card';
import { preview } from '@/lib/format';
import type {
  CaseDiagnosis,
  DiagnosisCluster,
  DiagnosisFinding,
  RunCaseItem,
  RunDiagnosis,
} from '@/lib/types';

interface ApiErrorBody {
  error?: string;
  message?: string;
}

async function call<T>(
  method: 'GET' | 'POST',
  path: string,
  body?: unknown,
): Promise<{ ok: true; data: T } | { ok: false; message: string }> {
  try {
    const response = await fetch(`/api/eval/${path}`, {
      method,
      headers: body === undefined ? undefined : { 'content-type': 'application/json' },
      body: body === undefined ? undefined : JSON.stringify(body),
      cache: 'no-store',
    });
    const payload = (await response.json().catch(() => ({}))) as T & ApiErrorBody;
    if (!response.ok) {
      return { ok: false, message: payload.message ?? `request failed (${response.status})` };
    }
    return { ok: true, data: payload as T };
  } catch (error) {
    return {
      ok: false,
      message: error instanceof Error ? error.message : 'request failed',
    };
  }
}

const CLUSTER_ORDER = ['transport', 'contract', 'execution'] as const;

function groupClusters(
  clusters: DiagnosisCluster[],
): Array<{ cluster: string; rows: DiagnosisCluster[] }> {
  const groups = new Map<string, DiagnosisCluster[]>();
  for (const row of clusters) {
    const existing = groups.get(row.cluster);
    if (existing) existing.push(row);
    else groups.set(row.cluster, [row]);
  }
  const ordered = [
    ...CLUSTER_ORDER.filter((c) => groups.has(c)),
    ...[...groups.keys()].filter((c) => !(CLUSTER_ORDER as readonly string[]).includes(c)),
  ];
  return ordered.map((cluster) => ({ cluster, rows: groups.get(cluster) ?? [] }));
}

function confidenceVariant(
  confidence: DiagnosisFinding['confidence'],
): 'destructive' | 'default' | 'muted' {
  if (confidence === 'high') return 'destructive';
  if (confidence === 'medium') return 'default';
  return 'muted';
}

export function DiagnosisPanel({
  runId,
  initial,
  cases,
}: {
  runId: string;
  initial: RunDiagnosis;
  cases: RunCaseItem[];
}) {
  const [diagnosis, setDiagnosis] = useState<RunDiagnosis>(initial);
  const [busyKey, setBusyKey] = useState<string | null>(null);
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [replays, setReplays] = useState<Record<string, string>>({});
  const casesById = new Map(cases.map((c) => [c.id, c]));
  const anyStored = diagnosis.items.some((item) => item.stored);

  async function refreshSnapshot(): Promise<void> {
    setBusyKey('run');
    const result = await call<RunDiagnosis>('POST', `v1/runs/${runId}/diagnosis`, {});
    setBusyKey(null);
    if (result.ok) setDiagnosis(result.data);
    else setErrors((prev) => ({ ...prev, run: result.message }));
  }

  async function diagnoseWithModel(caseId: string): Promise<void> {
    setBusyKey(`diagnose:${caseId}`);
    const result = await call<CaseDiagnosis>(
      'POST',
      `v1/runs/${runId}/cases/${caseId}/diagnose`,
      {},
    );
    setBusyKey(null);
    if (result.ok) {
      setDiagnosis((prev) => ({
        ...prev,
        items: prev.items.map((item) => (item.caseId === caseId ? result.data : item)),
      }));
    } else {
      setErrors((prev) => ({ ...prev, [caseId]: result.message }));
    }
  }

  async function replay(caseId: string): Promise<void> {
    setBusyKey(`replay:${caseId}`);
    const result = await call<{ id: string }>(
      'POST',
      `v1/runs/${runId}/cases/${caseId}/replay`,
      {},
    );
    setBusyKey(null);
    if (result.ok) {
      setReplays((prev) => ({ ...prev, [caseId]: result.data.id }));
    } else {
      setErrors((prev) => ({ ...prev, [caseId]: result.message }));
    }
  }

  const { summary } = diagnosis;
  return (
    <Card className="overflow-hidden">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border/60 px-4 py-3">
        <h2 className="text-sm font-medium">
          Failure diagnosis{' '}
          <span className="font-normal text-muted-foreground">
            — {summary.diagnosed} diagnosed · {summary.inconclusive} inconclusive of{' '}
            {summary.failedCases} failed
          </span>
        </h2>
        <div className="flex items-center gap-2">
          <Badge variant={anyStored ? 'success' : 'muted'}>
            {anyStored ? 'stored snapshot' : 'computed live'}
          </Badge>
          <Button
            type="button"
            variant="outline"
            size="sm"
            disabled={busyKey !== null}
            onClick={() => void refreshSnapshot()}
          >
            {busyKey === 'run' ? 'Storing…' : 'Recompute & store'}
          </Button>
        </div>
      </div>

      <div className="space-y-4 p-4">
        {errors.run ? <p className="text-xs text-rose-300">{errors.run}</p> : null}

        {diagnosis.clusters.length > 0 ? (
          <div className="space-y-2">
            {groupClusters(diagnosis.clusters).map(({ cluster, rows }) => (
              <div key={cluster}>
                <p className="text-[11px] font-medium uppercase tracking-wide text-muted-foreground">
                  {cluster}
                </p>
                <div className="mt-1 flex flex-wrap gap-1.5">
                  {rows.map((row) => (
                    <Link
                      key={row.kind}
                      href={`#diag-${row.caseIds[0]}`}
                      className="inline-flex items-center gap-1.5 rounded-md border border-border px-2 py-1 font-mono text-[11px] hover:bg-accent"
                    >
                      {row.kind}
                      <Badge variant="muted">{row.count}</Badge>
                    </Link>
                  ))}
                </div>
              </div>
            ))}
          </div>
        ) : (
          <p className="text-xs text-muted-foreground">
            No cluster: every failed case is inconclusive on current evidence. Each case below says
            what evidence is missing.
          </p>
        )}

        {diagnosis.items.map((item) => (
          <CaseDiagnosisCard
            key={item.caseId}
            item={item}
            runCase={casesById.get(item.caseId)}
            busyKey={busyKey}
            error={errors[item.caseId]}
            replayRunId={replays[item.caseId]}
            onDiagnose={() => void diagnoseWithModel(item.caseId)}
            onReplay={() => void replay(item.caseId)}
          />
        ))}
      </div>
    </Card>
  );
}

function CaseDiagnosisCard({
  item,
  runCase,
  busyKey,
  error,
  replayRunId,
  onDiagnose,
  onReplay,
}: {
  item: CaseDiagnosis;
  runCase: RunCaseItem | undefined;
  busyKey: string | null;
  error: string | undefined;
  replayRunId: string | undefined;
  onDiagnose: () => void;
  onReplay: () => void;
}) {
  const diagnosing = busyKey === `diagnose:${item.caseId}`;
  const replaying = busyKey === `replay:${item.caseId}`;
  const failedScores = (runCase?.scores ?? []).filter((s) => s.passed === false);
  const traceHref = runCase?.traceId ? `/traces/${runCase.traceId}` : null;

  return (
    <section
      id={`diag-${item.caseId}`}
      className="scroll-mt-4 rounded-md border border-border/60 p-3"
    >
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-mono text-[11px] text-muted-foreground">#{item.lineNo + 1}</span>
        <Badge variant={item.verdict === 'diagnosed' ? 'destructive' : 'muted'}>
          {item.verdict}
        </Badge>
        <Badge variant="outline">{item.localisation} localisation</Badge>
        <Badge variant="muted">
          {item.level}
          {item.replyLevel !== item.level ? ` (reply ${item.replyLevel})` : ''}
        </Badge>
        {item.stored ? <Badge variant="success">stored</Badge> : null}
        {runCase ? (
          <span
            className="min-w-0 flex-1 truncate text-xs text-muted-foreground"
            title={preview(runCase.input, 300)}
          >
            {preview(runCase.input, 140)}
          </span>
        ) : null}
      </div>

      {runCase ? (
        <div className="mt-3 grid gap-3 sm:grid-cols-2">
          <div>
            <p className="text-[11px] font-medium uppercase tracking-wide text-muted-foreground">
              Expected
            </p>
            <p className="mt-1 whitespace-pre-wrap break-words text-xs">
              {preview(runCase.expectedOutput, 600) || '—'}
            </p>
          </div>
          <div>
            <p className="text-[11px] font-medium uppercase tracking-wide text-muted-foreground">
              Actual
            </p>
            <p className="mt-1 whitespace-pre-wrap break-words text-xs">
              {preview(runCase.outputText, 600) || '—'}
            </p>
          </div>
        </div>
      ) : null}

      {failedScores.length > 0 ? (
        <div className="mt-3">
          <p className="text-[11px] font-medium uppercase tracking-wide text-muted-foreground">
            Failed scores
          </p>
          <ul className="mt-1 space-y-0.5">
            {failedScores.map((s) => (
              <li key={s.metric} className="font-mono text-[11px] text-rose-300">
                {s.metric}
                {s.reason ? <span className="text-muted-foreground"> — {s.reason}</span> : null}
              </li>
            ))}
          </ul>
        </div>
      ) : null}

      {item.verdict === 'inconclusive' ? (
        <div className="mt-3">
          <p className="text-[11px] font-medium uppercase tracking-wide text-muted-foreground">
            Why no culprit is named
          </p>
          <ul className="mt-1 list-disc space-y-0.5 pl-4 text-xs text-muted-foreground">
            {item.missingEvidence.map((note) => (
              <li key={note}>{note}</li>
            ))}
          </ul>
        </div>
      ) : (
        <ul className="mt-3 space-y-2">
          {item.findings.map((finding) => (
            <FindingLine
              key={`${finding.source}-${finding.kind}`}
              finding={finding}
              traceHref={traceHref}
            />
          ))}
        </ul>
      )}

      {item.rejectedClaims.length > 0 ? (
        <div className="mt-3">
          <p className="text-[11px] font-medium uppercase tracking-wide text-muted-foreground">
            Rejected model claims
          </p>
          <ul className="mt-1 space-y-0.5">
            {item.rejectedClaims.map((claim, index) => (
              <li key={`${claim.kind ?? 'unknown'}-${index}`} className="text-[11px] text-rose-300">
                <span className="font-mono">{claim.kind ?? 'unparseable'}</span> — {claim.reason}
              </li>
            ))}
          </ul>
        </div>
      ) : null}

      {item.attribution.status === 'unavailable' && item.attribution.reason ? (
        <p className="mt-3 text-[11px] text-muted-foreground">
          Model attribution unavailable: {item.attribution.reason}
        </p>
      ) : null}

      <div className="mt-3 flex flex-wrap items-center gap-2">
        <Button
          type="button"
          variant="outline"
          size="sm"
          disabled={busyKey !== null}
          onClick={onDiagnose}
        >
          {diagnosing ? 'Attributing…' : 'Diagnose with model'}
        </Button>
        <Button
          type="button"
          variant="outline"
          size="sm"
          disabled={busyKey !== null}
          onClick={onReplay}
        >
          {replaying ? 'Starting replay…' : 'Replay case'}
        </Button>
        {traceHref ? (
          <Link
            href={traceHref}
            className="inline-flex h-8 items-center rounded-md px-3 text-xs text-primary hover:underline"
          >
            Open trace timeline →
          </Link>
        ) : null}
        {replayRunId ? (
          <Link
            href={`/runs/${replayRunId}`}
            className="inline-flex h-8 items-center rounded-md px-3 text-xs text-emerald-300 hover:underline"
          >
            Replay run started — open it →
          </Link>
        ) : null}
      </div>
      {error ? <p className="mt-2 text-xs text-rose-300">{error}</p> : null}
    </section>
  );
}

function FindingLine({
  finding,
  traceHref,
}: {
  finding: DiagnosisFinding;
  traceHref: string | null;
}) {
  const evidenceCounts = finding.evidence.reduce<Record<string, number>>((acc, ref) => {
    acc[ref.type] = (acc[ref.type] ?? 0) + 1;
    return acc;
  }, {});
  const evidenceText = Object.entries(evidenceCounts)
    .map(([type, count]) => `${count} ${type}${count === 1 ? '' : 's'}`)
    .join(' · ');
  return (
    <li className="rounded-md border border-border/60 p-2.5">
      <p className="flex flex-wrap items-center gap-2">
        <span className="font-mono text-xs font-semibold">{finding.kind}</span>
        <Badge variant={confidenceVariant(finding.confidence)}>{finding.confidence}</Badge>
        {finding.source === 'model' ? <Badge variant="outline">model</Badge> : null}
        <span className="text-[11px] text-muted-foreground">
          {finding.cluster} · evidence: {evidenceText}
        </span>
      </p>
      <p className="mt-1 text-xs">{finding.summary}</p>
      {finding.suspects.length > 0 ? (
        <p className="mt-1 text-[11px] text-muted-foreground">
          Suspects:{' '}
          {finding.suspects.map((suspect, index) => (
            <span key={`${suspect.component ?? suspect.role}-${index}`}>
              {index > 0 ? ', ' : ''}
              {suspect.component ? (
                <span className="font-mono text-foreground">{suspect.component}</span>
              ) : (
                <span className="font-mono text-foreground">{suspect.role}</span>
              )}
              {suspect.component ? ` (${suspect.role})` : ''}
              {suspect.spanIds.length > 0 && traceHref ? (
                <>
                  {' '}
                  <Link href={traceHref} className="text-primary hover:underline">
                    {suspect.spanIds.length} span{suspect.spanIds.length === 1 ? '' : 's'}
                  </Link>
                </>
              ) : null}
            </span>
          ))}
        </p>
      ) : null}
      {finding.suggestedCheck ? (
        <p className="mt-1 text-[11px] text-muted-foreground">
          Suggested check: {finding.suggestedCheck}
        </p>
      ) : null}
    </li>
  );
}
