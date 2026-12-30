'use client';

/**
 * Judge calibration (v0.5.0 stage E): score cases yourself, then see how the
 * judge that produced this run's scores compares — per metric and judge
 * configuration, from the API's report over stored rows. A label is the score
 * you think the case deserved, on the same 0..1 scale as the metric.
 *
 * Writes go through `/api/eval` like the wizard's: the browser never holds
 * the project key, and the proxy's allow-list admits exactly these paths.
 */
import { useCallback, useEffect, useState } from 'react';

import { Badge } from '@/components/ui/badge';
import { Card } from '@/components/ui/card';
import type { CalibrationEntry, HumanLabel } from '@/lib/eval-types';
import { preview } from '@/lib/format';

export interface CalibratableCase {
  id: string;
  lineNo: number;
  input: unknown;
  outputText?: string | null;
  scores: Array<{ metric: string; value: number | null; passed: boolean | null }>;
}

interface ApiErrorBody {
  error?: string;
  message?: string;
}

async function call<T>(
  method: 'GET' | 'PUT',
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

function fmtStat(value: number | null): string {
  return value === null ? '—' : value.toFixed(2);
}

export function CalibrationPanel({
  runId,
  judgeMetrics,
  cases,
}: {
  runId: string;
  judgeMetrics: string[];
  cases: CalibratableCase[];
}) {
  const [metric, setMetric] = useState(judgeMetrics[0] ?? '');
  const [labels, setLabels] = useState<Record<string, number>>({});
  const [drafts, setDrafts] = useState<Record<string, string>>({});
  const [entries, setEntries] = useState<CalibrationEntry[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState<string | null>(null);

  const refresh = useCallback(async () => {
    const [labelResult, reportResult] = await Promise.all([
      call<{ items: HumanLabel[] }>('GET', `v1/runs/${runId}/labels`),
      call<{ metrics: CalibrationEntry[] }>('GET', `v1/runs/${runId}/calibration`),
    ]);
    if (!labelResult.ok) {
      setError(labelResult.message);
      return;
    }
    if (!reportResult.ok) {
      setError(reportResult.message);
      return;
    }
    setError(null);
    const byKey: Record<string, number> = {};
    for (const row of labelResult.data.items) {
      byKey[`${row.runCaseId}|${row.metric}`] = row.label;
    }
    setLabels(byKey);
    setEntries(reportResult.data.metrics);
  }, [runId]);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  async function saveLabel(caseId: string) {
    const key = `${caseId}|${metric}`;
    const raw = drafts[key] ?? (labels[key] !== undefined ? String(labels[key]) : '');
    const value = Number(raw);
    if (raw.trim() === '' || Number.isNaN(value) || value < 0 || value > 1) {
      setError('A label is a number between 0 and 1.');
      return;
    }
    setSaving(key);
    const result = await call<HumanLabel>(
      'PUT',
      `v1/runs/${runId}/cases/${caseId}/labels/${metric}`,
      { label: value },
    );
    setSaving(null);
    if (!result.ok) {
      setError(result.message);
      return;
    }
    setLabels((prev) => ({ ...prev, [key]: value }));
    setError(null);
    void refresh();
  }

  const metricEntries = entries.filter((entry) => entry.metric === metric);
  const labellable = cases.filter((c) => c.scores.some((s) => s.metric === metric));

  return (
    <Card className="overflow-hidden">
      <div className="flex flex-wrap items-center gap-2 border-b border-border/60 px-4 py-3">
        <h2 className="text-sm font-medium">Calibrate the judge</h2>
        <span className="text-xs text-muted-foreground">
          Score cases yourself (0–1); “—” means the statistic is undefined at this sample, not zero.
        </span>
        <span className="ml-auto flex gap-1">
          {judgeMetrics.map((id) => (
            <button
              key={id}
              type="button"
              onClick={() => setMetric(id)}
              className={
                id === metric
                  ? 'rounded-md bg-primary px-2 py-1 text-xs font-medium text-primary-foreground'
                  : 'rounded-md border border-border px-2 py-1 text-xs text-muted-foreground hover:text-foreground'
              }
            >
              {id}
            </button>
          ))}
        </span>
      </div>

      {error ? (
        <p className="border-b border-border/60 px-4 py-2 text-xs text-rose-300">{error}</p>
      ) : null}

      {metricEntries.length > 0 ? (
        <div className="overflow-x-auto border-b border-border/60">
          <table className="w-full text-sm">
            <thead>
              <tr className="text-left text-[11px] uppercase tracking-wide text-muted-foreground">
                <th className="px-4 py-2 font-medium">Judge configuration</th>
                <th className="px-4 py-2 font-medium">Labelled / paired</th>
                <th className="px-4 py-2 font-medium">MAE</th>
                <th className="px-4 py-2 font-medium">Bias</th>
                <th className="px-4 py-2 font-medium">Pearson</th>
                <th className="px-4 py-2 font-medium">Agreement</th>
                <th className="px-4 py-2 font-medium">κ</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-border/40">
              {metricEntries.map((entry, i) => (
                <tr key={`${entry.model ?? ''}|${entry.promptVersion ?? ''}|${i}`}>
                  <td className="px-4 py-2 font-mono text-xs">
                    {entry.model ?? '—'}{' '}
                    <span className="text-muted-foreground">{entry.promptVersion ?? ''}</span>
                  </td>
                  <td className="px-4 py-2 tabular-nums">
                    {entry.paired} / {entry.labelled}
                  </td>
                  <td className="px-4 py-2 tabular-nums">{fmtStat(entry.mae)}</td>
                  <td className="px-4 py-2 tabular-nums">{fmtStat(entry.bias)}</td>
                  <td className="px-4 py-2 tabular-nums">{fmtStat(entry.pearson)}</td>
                  <td className="px-4 py-2 tabular-nums">
                    {entry.agreement === null ? '—' : `${Math.round(entry.agreement * 100)}%`}
                  </td>
                  <td className="px-4 py-2 tabular-nums">{fmtStat(entry.kappa)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : labellable.length > 0 ? (
        <p className="border-b border-border/60 px-4 py-2 text-xs text-muted-foreground">
          No labels yet for {metric} — score a few cases below and the comparison appears here.
        </p>
      ) : null}

      <div className="divide-y divide-border/40">
        {labellable.map((c) => {
          const score = c.scores.find((s) => s.metric === metric);
          const key = `${c.id}|${metric}`;
          const saved = labels[key];
          const draft = drafts[key] ?? (saved !== undefined ? String(saved) : '');
          return (
            <div key={c.id} className="flex flex-wrap items-center gap-3 px-4 py-2.5">
              <span className="font-mono text-[11px] text-muted-foreground">#{c.lineNo + 1}</span>
              <span
                className="min-w-0 flex-1 truncate text-sm"
                title={preview(c.outputText ?? c.input, 400)}
              >
                {preview(c.outputText ?? c.input, 140)}
              </span>
              {score?.value === null || score?.value === undefined ? (
                <Badge variant="muted">unmeasured</Badge>
              ) : (
                <Badge variant={score.passed ? 'success' : 'destructive'}>
                  judge {score.value.toFixed(2)}
                </Badge>
              )}
              <label className="flex items-center gap-1.5 text-xs text-muted-foreground">
                your score
                <input
                  type="number"
                  min={0}
                  max={1}
                  step={0.05}
                  value={draft}
                  onChange={(e) => setDrafts((prev) => ({ ...prev, [key]: e.target.value }))}
                  className="w-20 rounded-md border border-border bg-background px-2 py-1 text-sm text-foreground"
                  placeholder="0–1"
                />
              </label>
              <button
                type="button"
                disabled={saving === key}
                onClick={() => void saveLabel(c.id)}
                className="rounded-md border border-border px-2.5 py-1 text-xs hover:bg-accent disabled:opacity-50"
              >
                {saving === key ? 'Saving…' : saved !== undefined ? 'Update' : 'Save'}
              </button>
              {saved !== undefined ? (
                <span className="text-xs text-muted-foreground">labelled {saved}</span>
              ) : null}
            </div>
          );
        })}
        {labellable.length === 0 ? (
          <p className="px-4 py-3 text-sm text-muted-foreground">
            No case in this run carries a {metric} score.
          </p>
        ) : null}
      </div>
    </Card>
  );
}
