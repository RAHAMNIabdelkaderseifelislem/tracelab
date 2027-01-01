'use client';

/**
 * Human annotation queue (#9): work through a run's cases keyboard-first,
 * writing `source: 'human'` scores through the existing labels endpoint.
 *
 * One case at a time. Filters (dataset tag, stored-score threshold,
 * unlabelled-only) narrow the queue client-side — no page reloads, no
 * refetch on save: the returned label is folded into local state and the
 * reviewer advances. Attribution comes from the signed-in member when
 * there is one; the server project key annotates as "dashboard".
 *
 * Keys (outside form fields): j/k or arrows move, s saves, p/f set a
 * boolean pass/fail, / jumps to the tag filter.
 */
import Link from 'next/link';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';

import { Badge } from '@/components/ui/badge';
import { Card } from '@/components/ui/card';
import {
  CATEGORIES,
  DEFAULT_FILTERS,
  type QueueFilters,
  type ThresholdOperator,
  agreementSummary,
  caseMetrics,
  caseScore,
  filterQueue,
} from '@/lib/annotation-queue';
import type { HumanLabel } from '@/lib/eval-types';
import { preview } from '@/lib/format';
import { type Me, errorText, fetchMe, sessionCall } from '@/lib/session';
import type { RunCaseItem } from '@/lib/types';

type Mode = 'numeric' | 'boolean' | 'categorical';

export function AnnotationQueue({
  runId,
  initialCases,
  initialLabels,
}: {
  runId: string;
  initialCases: RunCaseItem[];
  initialLabels: HumanLabel[];
}) {
  const [cases] = useState(initialCases);
  const [labels, setLabels] = useState<HumanLabel[]>(initialLabels);
  const [filters, setFilters] = useState<QueueFilters>(DEFAULT_FILTERS);
  const [index, setIndex] = useState(0);
  const [metric, setMetric] = useState('');
  const [mode, setMode] = useState<Mode>('numeric');
  const [numeric, setNumeric] = useState('0.5');
  const [boolValue, setBoolValue] = useState(true);
  const [category, setCategory] = useState(CATEGORIES[0]?.name ?? 'correct');
  const [comment, setComment] = useState('');
  const [me, setMe] = useState<Me | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [savedNote, setSavedNote] = useState<string | null>(null);
  const tagFilterRef = useRef<HTMLInputElement>(null);

  const metrics = useMemo(() => caseMetrics(cases), [cases]);
  const effectiveMetric = metric || metrics[0] || '';

  useEffect(() => {
    void fetchMe().then(setMe);
  }, []);

  const queue = useMemo(
    () => filterQueue(cases, labels, { ...filters, metric: effectiveMetric }),
    [cases, labels, filters, effectiveMetric],
  );
  const clampedIndex = Math.min(index, Math.max(queue.length - 1, 0));
  const current: RunCaseItem | undefined = queue[clampedIndex];
  const summary = useMemo(() => agreementSummary(cases, labels), [cases, labels]);

  const labeler =
    me?.member?.displayName?.trim() || me?.member?.email || me?.memberId || 'dashboard';

  const move = useCallback(
    (delta: number) => {
      setIndex((i) => Math.min(Math.max(i + delta, 0), Math.max(queue.length - 1, 0)));
    },
    [queue.length],
  );

  const save = useCallback(async () => {
    if (!current || !effectiveMetric || busy) return;

    let label: number;
    let note = comment.trim();
    if (mode === 'numeric') {
      const parsed = Number(numeric);
      if (!Number.isFinite(parsed) || parsed < 0 || parsed > 1) {
        setError('Numeric label must be a number between 0 and 1.');
        return;
      }
      label = parsed;
    } else if (mode === 'boolean') {
      label = boolValue ? 1 : 0;
    } else {
      const chosen = CATEGORIES.find((c) => c.name === category) ?? CATEGORIES[0];
      label = chosen?.value ?? 0.5;
      note = `[category:${chosen?.name ?? category}]${note ? ` ${note}` : ''}`;
    }

    setBusy(true);
    setError(null);
    const result = await sessionCall<HumanLabel>(
      'PUT',
      `v1/runs/${runId}/cases/${current.id}/labels/${encodeURIComponent(effectiveMetric)}`,
      { label, labeler, note: note || null },
    );
    setBusy(false);
    if (!result.ok) {
      setError(errorText(result.error));
      return;
    }
    setLabels((prev) => {
      const rest = prev.filter(
        (l) => !(l.runCaseId === result.data.runCaseId && l.metric === result.data.metric),
      );
      return [...rest, result.data];
    });
    setComment('');
    setSavedNote(`Saved ${effectiveMetric} = ${label} for ${current.id} as ${labeler}.`);
    // Stay at the same index: with unlabelled-only on, the next case slides in.
  }, [busy, category, comment, current, effectiveMetric, labeler, mode, numeric, boolValue, runId]);

  useEffect(() => {
    const handler = (event: KeyboardEvent) => {
      const target = event.target as HTMLElement | null;
      const typing =
        target &&
        (target.tagName === 'INPUT' ||
          target.tagName === 'TEXTAREA' ||
          target.tagName === 'SELECT');
      if (typing) return;
      if (event.metaKey || event.ctrlKey || event.altKey) return;
      switch (event.key) {
        case 'j':
        case 'ArrowDown':
          event.preventDefault();
          move(1);
          break;
        case 'k':
        case 'ArrowUp':
          event.preventDefault();
          move(-1);
          break;
        case 's':
          event.preventDefault();
          void save();
          break;
        case 'p':
          setMode('boolean');
          setBoolValue(true);
          break;
        case 'f':
          setMode('boolean');
          setBoolValue(false);
          break;
        case '/':
          event.preventDefault();
          tagFilterRef.current?.focus();
          break;
      }
    };
    window.addEventListener('keydown', handler);
    return () => window.removeEventListener('keydown', handler);
  }, [move, save]);

  const setFilter = (patch: Partial<QueueFilters>) => {
    setFilters((f) => ({ ...f, ...patch }));
    setIndex(0);
  };

  return (
    <div className="space-y-4">
      <Card className="p-4">
        <div className="flex flex-wrap items-end gap-3">
          <label className="flex flex-col gap-1 text-xs text-muted-foreground">
            Tag contains
            <input
              ref={tagFilterRef}
              value={filters.tag}
              onChange={(e) => setFilter({ tag: e.target.value })}
              placeholder="any tag"
              className="rounded-md border border-border bg-background px-2 py-1.5 text-sm text-foreground"
            />
          </label>
          <label className="flex flex-col gap-1 text-xs text-muted-foreground">
            Stored score for
            <select
              value={effectiveMetric}
              onChange={(e) => {
                setMetric(e.target.value);
                setIndex(0);
              }}
              className="rounded-md border border-border bg-background px-2 py-1.5 text-sm text-foreground"
            >
              {metrics.map((m) => (
                <option key={m} value={m}>
                  {m}
                </option>
              ))}
            </select>
          </label>
          <label className="flex flex-col gap-1 text-xs text-muted-foreground">
            Threshold
            <span className="flex items-center gap-1">
              <select
                value={filters.operator}
                onChange={(e) => setFilter({ operator: e.target.value as ThresholdOperator })}
                className="rounded-md border border-border bg-background px-2 py-1.5 text-sm text-foreground"
              >
                <option value="le">≤</option>
                <option value="ge">≥</option>
                <option value="any">any</option>
              </select>
              <input
                type="number"
                step="0.05"
                min={0}
                max={1}
                value={filters.threshold}
                disabled={filters.operator === 'any'}
                onChange={(e) => setFilter({ threshold: Number(e.target.value) })}
                className="w-20 rounded-md border border-border bg-background px-2 py-1.5 text-sm text-foreground"
              />
            </span>
          </label>
          <label className="flex items-center gap-2 pb-2 text-sm">
            <input
              type="checkbox"
              checked={filters.onlyUnlabelled}
              onChange={(e) => setFilter({ onlyUnlabelled: e.target.checked })}
            />
            unlabelled only
          </label>
          <span className="pb-1.5 text-sm text-muted-foreground">
            Queue: {queue.length} of {cases.length} cases · labelled: {summary.labelled} · paired
            MAE: {summary.mae === null ? '—' : summary.mae.toFixed(3)}
          </span>
        </div>
      </Card>

      {!current ? (
        <Card className="p-8 text-center">
          <p className="text-sm text-muted-foreground">
            {cases.length === 0
              ? 'This run has no cases to annotate.'
              : 'No cases match the current filters — everything here is already labelled, or the tag/threshold excludes it.'}
          </p>
        </Card>
      ) : (
        <div className="grid gap-4 lg:grid-cols-[1fr_380px]">
          <Card className="space-y-3 p-4">
            <div className="flex flex-wrap items-center gap-2">
              <span className="font-mono text-xs">
                {current.id} · line {current.lineNo}
              </span>
              {(current.tags ?? []).map((t) => (
                <Badge key={t} variant="outline">
                  {t}
                </Badge>
              ))}
              {current.traceId ? (
                <Link
                  href={`/traces/${current.traceId}`}
                  className="text-xs text-primary hover:underline"
                >
                  open trace
                </Link>
              ) : null}
              <span className="ml-auto text-xs text-muted-foreground">
                {clampedIndex + 1} / {queue.length}
              </span>
            </div>
            <div>
              <h3 className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">
                Input
              </h3>
              <pre className="mt-1 whitespace-pre-wrap rounded-md bg-muted/40 p-3 text-sm">
                {preview(current.input)}
              </pre>
            </div>
            {current.expectedOutput !== undefined ? (
              <div>
                <h3 className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">
                  Expected
                </h3>
                <pre className="mt-1 whitespace-pre-wrap rounded-md bg-muted/40 p-3 text-sm">
                  {preview(current.expectedOutput)}
                </pre>
              </div>
            ) : null}
            <div>
              <h3 className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">
                Output
              </h3>
              <pre className="mt-1 whitespace-pre-wrap rounded-md bg-muted/40 p-3 text-sm">
                {preview(current.outputText)}
              </pre>
            </div>
            <div>
              <h3 className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">
                Stored scores
              </h3>
              <table className="mt-1 w-full text-sm">
                <tbody>
                  {current.scores.map((s, i) => (
                    <tr key={`${s.metric}-${i}`} className="border-b border-border/40">
                      <td className="py-1 font-mono text-xs">{s.metric}</td>
                      <td className="py-1">{s.value === null ? '—' : s.value.toFixed(3)}</td>
                      <td className="py-1 text-muted-foreground">
                        {s.passed === null ? 'unavailable' : s.passed ? 'pass' : 'fail'}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </Card>

          <Card className="h-fit space-y-3 p-4">
            <div>
              <h3 className="text-sm font-semibold">Your label</h3>
              <p className="text-xs text-muted-foreground">
                Metric <span className="font-mono">{effectiveMetric || '—'}</span>
                {effectiveMetric && caseScore(current, effectiveMetric) !== null
                  ? ` · stored ${caseScore(current, effectiveMetric)?.toFixed(3)}`
                  : ''}
                {' · as '}
                {labeler}
              </p>
            </div>

            <div className="flex gap-1" role="tablist" aria-label="Label type">
              {(['numeric', 'boolean', 'categorical'] as Mode[]).map((m) => (
                <button
                  key={m}
                  type="button"
                  onClick={() => setMode(m)}
                  className={`rounded-md border px-2.5 py-1 text-xs capitalize ${
                    mode === m
                      ? 'border-primary bg-primary text-primary-foreground'
                      : 'border-border hover:bg-accent'
                  }`}
                >
                  {m}
                </button>
              ))}
            </div>

            {mode === 'numeric' ? (
              <label className="flex flex-col gap-1 text-xs text-muted-foreground">
                Score 0…1
                <input
                  type="number"
                  step="0.05"
                  min={0}
                  max={1}
                  value={numeric}
                  onChange={(e) => setNumeric(e.target.value)}
                  className="rounded-md border border-border bg-background px-2 py-1.5 text-sm text-foreground"
                />
              </label>
            ) : mode === 'boolean' ? (
              <div className="flex gap-2">
                <button
                  type="button"
                  onClick={() => setBoolValue(true)}
                  className={`rounded-md border px-3 py-1.5 text-sm ${boolValue ? 'border-primary bg-primary text-primary-foreground' : 'border-border hover:bg-accent'}`}
                >
                  Pass (1)
                </button>
                <button
                  type="button"
                  onClick={() => setBoolValue(false)}
                  className={`rounded-md border px-3 py-1.5 text-sm ${!boolValue ? 'border-primary bg-primary text-primary-foreground' : 'border-border hover:bg-accent'}`}
                >
                  Fail (0)
                </button>
              </div>
            ) : (
              <label className="flex flex-col gap-1 text-xs text-muted-foreground">
                Category (stored as its 0…1 value)
                <select
                  value={category}
                  onChange={(e) => setCategory(e.target.value)}
                  className="rounded-md border border-border bg-background px-2 py-1.5 text-sm text-foreground"
                >
                  {CATEGORIES.map((c) => (
                    <option key={c.name} value={c.name}>
                      {c.name} ({c.value})
                    </option>
                  ))}
                </select>
              </label>
            )}

            <label className="flex flex-col gap-1 text-xs text-muted-foreground">
              Comment (optional)
              <textarea
                value={comment}
                onChange={(e) => setComment(e.target.value)}
                rows={3}
                className="rounded-md border border-border bg-background px-2 py-1.5 text-sm text-foreground"
                placeholder="Why this score?"
              />
            </label>

            {error ? <p className="text-sm text-destructive">{error}</p> : null}
            {savedNote ? <p className="text-sm text-muted-foreground">{savedNote}</p> : null}

            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={() => void save()}
                disabled={busy}
                className="rounded-md bg-primary px-3 py-1.5 text-sm font-medium text-primary-foreground disabled:opacity-50"
              >
                {busy ? 'Saving…' : 'Save label (s)'}
              </button>
              <button
                type="button"
                onClick={() => move(-1)}
                disabled={clampedIndex === 0}
                className="rounded-md border border-border px-3 py-1.5 text-sm disabled:opacity-50"
              >
                Prev (k)
              </button>
              <button
                type="button"
                onClick={() => move(1)}
                disabled={clampedIndex >= queue.length - 1}
                className="rounded-md border border-border px-3 py-1.5 text-sm disabled:opacity-50"
              >
                Next (j)
              </button>
            </div>
            <p className="text-xs text-muted-foreground">
              Keys: j/k move · s save · p pass · f fail · / tag filter
            </p>
          </Card>
        </div>
      )}

      <Card className="overflow-hidden">
        <h2 className="px-4 pt-3 text-sm font-semibold">Agreement on this run</h2>
        {summary.labelled === 0 ? (
          <p className="px-4 py-3 text-sm text-muted-foreground">No human labels yet.</p>
        ) : (
          <table className="mt-2 w-full text-sm">
            <thead>
              <tr className="border-b border-border/60 text-left text-[11px] uppercase tracking-wide text-muted-foreground">
                <th className="px-4 py-2 font-medium">Metric</th>
                <th className="px-4 py-2 font-medium">Labelled</th>
                <th className="px-4 py-2 font-medium">Paired</th>
                <th className="px-4 py-2 font-medium">MAE vs stored</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-border/40">
              {summary.perMetric.map((m) => (
                <tr key={m.metric}>
                  <td className="px-4 py-2 font-mono text-xs">{m.metric}</td>
                  <td className="px-4 py-2">{m.labelled}</td>
                  <td className="px-4 py-2">{m.paired}</td>
                  <td className="px-4 py-2">{m.mae === null ? '—' : m.mae.toFixed(3)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
        {summary.perReviewer.length > 0 ? (
          <p className="px-4 py-3 text-sm text-muted-foreground">
            Reviewers: {summary.perReviewer.map((r) => `${r.labeler} (${r.labels})`).join(' · ')}
          </p>
        ) : null}
      </Card>
    </div>
  );
}
