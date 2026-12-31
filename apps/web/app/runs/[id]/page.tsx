import Link from 'next/link';

import { Badge } from '@/components/ui/badge';
import { Card } from '@/components/ui/card';
import {
  apiConfigured,
  getMetricKinds,
  getRun,
  getRunArchitecture,
  getRunCases,
  getRunDiagnosis,
} from '@/lib/api';
import { fmtMs, fmtNum, fmtTime, fmtUsd, preview } from '@/lib/format';
import type {
  ArchitectureReport,
  CaseDiagnosis,
  EvidenceLevel,
  RunCaseItem,
  RunDetail,
} from '@/lib/types';

import { ArchitectureGraph } from './ArchitectureGraph';
import { CalibrationPanel } from './CalibrationPanel';
import { DiagnosisPanel } from './DiagnosisPanel';

export const dynamic = 'force-dynamic';

function LevelBadge({ level, replyLevel }: { level: EvidenceLevel; replyLevel?: EvidenceLevel }) {
  const variant = level === 'L2' ? 'success' : level === 'L1' ? 'default' : 'muted';
  return (
    <span className="inline-flex items-center gap-1.5">
      <Badge variant={variant}>{level}</Badge>
      {replyLevel && replyLevel !== level ? (
        <span className="text-[11px] text-muted-foreground">reply {replyLevel}</span>
      ) : null}
    </span>
  );
}

function StatusBadge({ status }: { status: RunDetail['status'] }) {
  const variant =
    status === 'succeeded'
      ? 'success'
      : status === 'failed' || status === 'cancelled'
        ? 'destructive'
        : status === 'capped'
          ? 'default'
          : 'muted';
  return <Badge variant={variant}>{status}</Badge>;
}

export default async function RunDetailPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  const [run, cases, architecture, metricKinds, diagnosis] = await Promise.all([
    getRun(id),
    getRunCases(id),
    getRunArchitecture(id),
    getMetricKinds(),
    getRunDiagnosis(id),
  ]);

  if (!run) {
    return (
      <Card className="p-8 text-center">
        <p className="text-sm text-muted-foreground">
          {apiConfigured ? (
            <>
              No run <span className="font-mono">{id}</span> in this project.
            </>
          ) : (
            'Runs need a configured API — set TRACELAB_API_URL (see lib/api.ts). No demo run is fabricated in its place.'
          )}
        </p>
        <Link href="/runs" className="mt-3 inline-block text-sm text-primary hover:underline">
          Back to runs
        </Link>
      </Card>
    );
  }

  // Calibration needs to know which of the run's metrics were judge-scored;
  // the catalog is the authority, and without it the panel simply stays away.
  const judgeMetrics = [...new Set(cases.flatMap((c) => c.scores.map((s) => s.metric)))].filter(
    (metric) => metricKinds?.get(metric) === 'model_graded',
  );

  // The diagnosis roll-up, keyed for the cases table's per-row chip. Absent
  // when the API cannot answer; the panel below stays away with it.
  const diagnosisByCase = new Map<string, CaseDiagnosis>(
    (diagnosis?.items ?? []).map((item) => [item.caseId, item]),
  );

  const durationMs =
    run.startedAt && run.finishedAt ? Date.parse(run.finishedAt) - Date.parse(run.startedAt) : null;

  return (
    <div className="space-y-4">
      <div>
        <Link href="/runs" className="text-xs text-muted-foreground hover:text-foreground">
          ← Runs
        </Link>
        <h1 className="mt-1 flex flex-wrap items-center gap-2 text-xl font-semibold tracking-tight">
          <StatusBadge status={run.status} />
          <LevelBadge level={run.level} />
          <span className="font-mono text-base">{run.id}</span>
        </h1>
        <p className="mt-1 text-xs text-muted-foreground">
          Created {fmtTime(run.createdAt)}
          {run.targetId ? (
            <>
              {' · target '}
              <span className="font-mono">{run.targetId}</span>
            </>
          ) : null}
        </p>
      </div>

      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-5">
        <Fact label="Cases" value={`${run.completedCases}/${run.totalCases} completed`} />
        <Fact
          label="Failed / errors"
          value={`${run.failedCases} failed · ${run.errorCases} errors`}
        />
        <Fact label="Cost" value={fmtUsd(run.totalCostUsd)} />
        <Fact label="Duration" value={durationMs === null ? '—' : fmtMs(durationMs)} />
        <Fact
          label="Spans observed"
          value={
            architecture.data
              ? fmtNum(architecture.data.summary.spans)
              : run.evidence?.spans !== undefined
                ? fmtNum(run.evidence.spans)
                : '—'
          }
        />
      </div>

      <ArchitectureSection
        report={architecture.data}
        complete={architecture.data?.summary.complete}
      />

      {diagnosis && diagnosis.items.length > 0 ? (
        <DiagnosisPanel runId={run.id} initial={diagnosis} cases={cases} />
      ) : null}

      <Card className="overflow-hidden">
        <div className="border-b border-border/60 px-4 py-3">
          <h2 className="text-sm font-medium">Cases</h2>
        </div>
        {cases.length === 0 ? (
          <p className="px-4 py-6 text-sm text-muted-foreground">
            No cases recorded for this run yet.
          </p>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead>
                <tr className="border-b border-border/60 text-left text-[11px] uppercase tracking-wide text-muted-foreground">
                  <th className="px-4 py-2 font-medium">Case</th>
                  <th className="px-4 py-2 font-medium">Status</th>
                  <th className="px-4 py-2 font-medium">Evidence</th>
                  <th className="px-4 py-2 font-medium">Spans</th>
                  <th className="px-4 py-2 font-medium">Latency</th>
                  <th className="px-4 py-2 font-medium">Cost</th>
                  <th className="px-4 py-2 font-medium">Scores</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border/40">
                {cases.map((c) => (
                  <CaseRow key={c.id} c={c} diagnosis={diagnosisByCase.get(c.id)} />
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>

      {judgeMetrics.length > 0 ? (
        <CalibrationPanel runId={run.id} judgeMetrics={judgeMetrics} cases={cases} />
      ) : null}
    </div>
  );
}

function CaseRow({ c, diagnosis }: { c: RunCaseItem; diagnosis?: CaseDiagnosis }) {
  const measured = c.scores.filter((s) => s.value !== null);
  const passed = measured.filter((s) => s.passed).length;
  const firstFailure = c.scores.find((s) => s.passed === false || s.unavailableReason);
  const primaryKind = diagnosis?.findings[0]?.kind;
  return (
    <tr className="align-top">
      <td className="max-w-md px-4 py-2.5">
        <p className="flex items-baseline gap-2">
          <span className="shrink-0 font-mono text-[11px] text-muted-foreground">
            #{c.lineNo + 1}
          </span>
          <span className="truncate" title={preview(c.input, 300)}>
            {preview(c.input, 120)}
          </span>
        </p>
        {c.errorClass ? (
          <p className="mt-0.5 pl-8 font-mono text-[11px] text-rose-300">
            {c.errorClass}
            {c.errorMessage ? `: ${c.errorMessage}` : ''}
          </p>
        ) : null}
        {diagnosis ? (
          <p className="mt-0.5 pl-8 text-[11px]">
            <a href={`#diag-${c.id}`} className="font-mono text-primary hover:underline">
              {diagnosis.verdict === 'inconclusive'
                ? 'inconclusive — why?'
                : `${primaryKind ?? 'diagnosed'} (${diagnosis.findings[0]?.confidence ?? ''})`}
            </a>
          </p>
        ) : null}
      </td>
      <td className="px-4 py-2.5">
        <Badge
          variant={
            c.status === 'succeeded' || c.status === 'passed'
              ? 'success'
              : c.status === 'error' || c.status === 'failed'
                ? 'destructive'
                : 'muted'
          }
        >
          {c.status}
        </Badge>
      </td>
      <td className="px-4 py-2.5">
        <LevelBadge level={c.level} replyLevel={c.replyLevel} />
      </td>
      <td className="px-4 py-2.5 font-mono text-xs tabular-nums">
        {c.spanCount > 0 && c.traceId ? (
          <Link href={`/traces/${c.traceId}`} className="text-primary hover:underline">
            {c.spanCount} →
          </Link>
        ) : (
          <span className="text-muted-foreground">{c.spanCount}</span>
        )}
      </td>
      <td className="px-4 py-2.5 font-mono text-xs tabular-nums">{fmtMs(c.latencyMs)}</td>
      <td className="px-4 py-2.5 font-mono text-xs tabular-nums">{fmtUsd(c.costUsd)}</td>
      <td className="px-4 py-2.5 text-xs text-muted-foreground">
        {measured.length === 0 ? (
          '—'
        ) : (
          <span
            title={
              firstFailure
                ? (firstFailure.reason ?? firstFailure.unavailableReason ?? '')
                : undefined
            }
          >
            {passed}/{measured.length} passed
            {firstFailure?.metric ? ` · ${firstFailure.metric} failed` : ''}
          </span>
        )}
      </td>
    </tr>
  );
}

function ArchitectureSection({
  report,
  complete,
}: {
  report: ArchitectureReport | null;
  complete?: boolean;
}) {
  if (!report) {
    return (
      <Card className="p-6">
        <h2 className="text-sm font-medium">Architecture</h2>
        <p className="mt-2 text-sm text-muted-foreground">
          The declared-vs-observed graph needs the API — it is computed from this run&apos;s spans
          and target declaration, and no substitute is drawn in its absence.
        </p>
      </Card>
    );
  }

  const { summary, gaps } = report;
  const gapGroups: Array<{ title: string; blurb: string; items: string[] }> = [
    {
      title: 'Missing',
      blurb: 'declared, never observed in any run of this target',
      items: gaps.missing.map((c) => `${c.id} — ${c.reason ?? 'declared but never observed'}`),
    },
    {
      title: 'Never exercised',
      blurb: 'observed in another run, not reached here',
      items: gaps.neverExercised.map(
        (c) => `${c.id} — ${c.reason ?? 'observed in another run of this target'}`,
      ),
    },
    {
      title: 'Unexpected',
      blurb: 'observed here, not declared',
      items: gaps.unexpected.map((c) => `${c.id} — ${c.reason ?? 'observed but not declared'}`),
    },
    {
      title: 'Unobserved edges',
      blurb: 'declared edges that never fired',
      items: gaps.unobservedEdges.map((e) => `${e.from} → ${e.to}`),
    },
  ];
  const hasGaps = gapGroups.some((g) => g.items.length > 0);

  return (
    <Card className="overflow-hidden">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border/60 px-4 py-3">
        <h2 className="text-sm font-medium">Architecture — declared vs observed</h2>
        {summary.declaredComponents === 0 ? (
          <Badge variant="muted">no declaration to check against</Badge>
        ) : complete ? (
          <Badge variant="success">complete</Badge>
        ) : (
          <Badge variant="destructive">gaps found</Badge>
        )}
      </div>
      <div className="p-4">
        <p className="mb-3 text-xs text-muted-foreground">
          {summary.observedComponents} of {summary.declaredComponents} declared components observed
          · {fmtNum(summary.spans)} spans in this run&apos;s traces
          {report.traceIds.length > 0
            ? ` · ${report.traceIds.length} trace${report.traceIds.length === 1 ? '' : 's'}`
            : ''}
        </p>

        {summary.spans === 0 && summary.declaredComponents === 0 ? (
          <p className="py-4 text-sm text-muted-foreground">
            No spans and no declaration: there is no graph to draw, and none is invented.
          </p>
        ) : (
          <ArchitectureGraph report={report} />
        )}

        {summary.declaredComponents === 0 && summary.spans > 0 ? (
          <p className="mt-3 text-xs text-muted-foreground">
            The target declares no components, so the report can never be complete — there is
            nothing to check the observed graph against.
          </p>
        ) : null}

        {hasGaps ? (
          <div className="mt-4 grid gap-3 sm:grid-cols-2">
            {gapGroups
              .filter((g) => g.items.length > 0)
              .map((g) => (
                <div key={g.title} className="rounded-md border border-border/60 p-3">
                  <p className="text-xs font-medium">
                    {g.title} <span className="font-normal text-muted-foreground">— {g.blurb}</span>
                  </p>
                  <ul className="mt-1.5 space-y-0.5">
                    {g.items.map((item) => (
                      <li key={item} className="font-mono text-[11px] text-muted-foreground">
                        {item}
                      </li>
                    ))}
                  </ul>
                </div>
              ))}
          </div>
        ) : summary.declaredComponents > 0 ? (
          <p className="mt-3 text-xs text-emerald-300">
            No gaps: every declared component produced a span and every declared edge fired.
          </p>
        ) : null}
      </div>
    </Card>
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
