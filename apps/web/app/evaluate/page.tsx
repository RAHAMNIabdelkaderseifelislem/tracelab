'use client';

/**
 * The evaluation wizard: add a target, upload a dataset, run it, read the result.
 *
 * It talks only to `/api/eval/*`, which holds the project key on the server — see
 * that route's comment. Everything here is about being honest with the operator:
 *
 * - A score that could not be measured renders as **unavailable + why**, never as 0.
 *   That is the whole product in one cell, so the UI must not undo it.
 * - A target outside `sandbox` requires an explicit tick before submission, and the
 *   warning stays on screen afterwards, because a run against production has
 *   already happened by then.
 * - The run is polled, not awaited: `POST /v1/runs` answers 202 before any target is
 *   called, so progress is the counters climbing.
 */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';

import type {
  CaseRow,
  CoverageRow,
  DatasetSummary,
  MetricSpec,
  ProbeResult,
  RunDetail,
  ScoreRow,
  TargetSummary,
} from '@/lib/eval-types';

const ENVIRONMENTS = ['sandbox', 'dev', 'staging', 'production'] as const;
const CONNECTORS = [
  { id: 'http_json', label: 'HTTP + JSON mapping' },
  { id: 'openai_chat', label: 'OpenAI-compatible chat' },
  { id: 'sse_stream', label: 'HTTP + SSE stream' },
  { id: 'mcp', label: 'MCP tool server' },
] as const;

/** The default mapping for the demo agent, prefilled because it is the common shape. */
const DEMO_MAPPING = {
  outputPath: '$.output',
  textPath: '$.output.text',
  toolCallsPath: '$.toolCalls',
  usagePath: '$.usage',
  costPath: '$.costUsd',
  stepsPath: '$.steps',
};

const SAMPLE_DATASET = [
  {
    input: 'How long do refunds take?',
    expectedOutput: 'Refunds are available within 30 days of purchase.',
    expectedFacts: ['30 days'],
    tags: ['policy'],
  },
  {
    input: 'What is the status of order A-1001?',
    expectedOutput: 'Order A-1001 shipped from Rotterdam and is due in 2 days.',
    expectedTools: ['lookup_order'],
    tags: ['tools'],
  },
].map((row) => JSON.stringify(row));

const LEVEL_ORDER: Record<string, number> = { L0: 0, L1: 1, L2: 2 };

const GROUP_ORDER = [
  'task_success',
  'groundedness',
  'retrieval',
  'tool_use',
  'trajectory',
  'safety',
  'performance',
  'cost_tokens',
  'reliability',
];
const GROUP_LABELS: Record<string, string> = {
  task_success: 'Task success & correctness',
  groundedness: 'Groundedness & hallucination',
  retrieval: 'Retrieval',
  tool_use: 'Tool use',
  trajectory: 'Trajectory',
  safety: 'Safety',
  performance: 'Performance',
  cost_tokens: 'Cost & tokens',
  reliability: 'Reliability',
};

/** Preset bundles for the selection menu (v0.5.0 stage F). Greyed members are skipped. */
const PRESETS: Record<string, string[]> = {
  Chat: ['status.ok', 'output.exact', 'output.contains', 'facts.covered', 'safety.pii_leak'],
  RAG: [
    'status.ok',
    'retrieval.context_precision',
    'retrieval.context_recall',
    'retrieval.context_mrr',
    'retrieval.context_ndcg',
    'judge.groundedness',
    'judge.correctness',
  ],
  'Tool agent': [
    'status.ok',
    'tools.expected',
    'tools.selection',
    'tools.arguments',
    'tools.order',
    'tools.redundant',
    'trajectory.loops',
  ],
  'Multi-agent': [
    'status.ok',
    'tools.expected',
    'tools.selection',
    'tools.arguments',
    'tools.order',
    'tools.redundant',
    'trajectory.loops',
    'steps.within',
    'cost.budget',
    'tokens.budget',
    'latency.budget',
  ],
};

/** The backend's CSV header aliases, canonicalised so greying matches import. */
const CSV_FIELD_ALIASES: Record<string, string> = {
  expected: 'expectedOutput',
  expected_output: 'expectedOutput',
  expectedoutput: 'expectedOutput',
  expected_tools: 'expectedTools',
  expectedtools: 'expectedTools',
  expected_facts: 'expectedFacts',
  expectedfacts: 'expectedFacts',
  expected_context: 'expectedContext',
  expectedcontext: 'expectedContext',
  expected_tool_calls: 'expectedToolCalls',
  expectedtoolcalls: 'expectedToolCalls',
  expected_refusal: 'expectedRefusal',
  expectedrefusal: 'expectedRefusal',
};

/** Which dataset fields the current file actually contains — the menu's grey-out signal. */
function datasetFieldsIn(content: string, format: 'jsonl' | 'csv'): Set<string> {
  const fields = new Set<string>();
  const add = (raw: string) => fields.add(CSV_FIELD_ALIASES[raw] ?? raw);
  if (format === 'csv') {
    (content.split('\n')[0] ?? '')
      .split(',')
      .map((name) => name.trim())
      .filter(Boolean)
      .forEach(add);
  } else {
    for (const line of content.split('\n').slice(0, 50)) {
      const trimmed = line.trim();
      if (!trimmed) continue;
      try {
        const row = JSON.parse(trimmed) as Record<string, unknown>;
        if (row && typeof row === 'object') Object.keys(row).forEach(add);
      } catch {
        // Not JSON: nothing honest to learn from this line.
      }
    }
  }
  return fields;
}

function datasetCaseCount(content: string, format: 'jsonl' | 'csv'): number {
  const lines = content.split('\n').filter((line) => line.trim() !== '');
  return format === 'csv' ? Math.max(0, lines.length - 1) : lines.length;
}

type Step = 1 | 2 | 3 | 4;

interface ApiError {
  error?: string;
  message?: string;
  issues?: { path: string; message: string; line?: number }[];
}

async function call<T>(
  method: 'GET' | 'POST',
  path: string,
  body?: unknown,
): Promise<{ ok: true; data: T } | { ok: false; status: number; error: ApiError }> {
  try {
    const response = await fetch(`/api/eval/${path}`, {
      method,
      headers: body === undefined ? undefined : { 'content-type': 'application/json' },
      body: body === undefined ? undefined : JSON.stringify(body),
      cache: 'no-store',
    });
    const payload = (await response.json().catch(() => ({}))) as T & ApiError;
    if (!response.ok) return { ok: false, status: response.status, error: payload };
    return { ok: true, data: payload as T };
  } catch (error) {
    return {
      ok: false,
      status: 0,
      error: {
        error: 'network',
        message: error instanceof Error ? error.message : 'request failed',
      },
    };
  }
}

export default function EvaluatePage() {
  const [step, setStep] = useState<Step>(1);

  // -- step 1: target ------------------------------------------------------
  const [targets, setTargets] = useState<TargetSummary[]>([]);
  const [targetName, setTargetName] = useState('demo-agent');
  const [environment, setEnvironment] = useState<(typeof ENVIRONMENTS)[number]>('sandbox');
  const [connectorKind, setConnectorKind] =
    useState<(typeof CONNECTORS)[number]['id']>('http_json');
  const [url, setUrl] = useState('http://127.0.0.1:8099/run');
  const [mapping, setMapping] = useState<Record<string, string>>(DEMO_MAPPING);
  // MCP (v0.8.0): the default tool every case calls; a case may override per
  // item with input.tool. Blank means the dataset must name the tool.
  const [mcpTool, setMcpTool] = useState('');
  const [targetId, setTargetId] = useState<string | null>(null);
  const [targetVersionId, setTargetVersionId] = useState<string | null>(null);
  const [probe, setProbe] = useState<ProbeResult | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);

  // -- step 2: dataset ----------------------------------------------------
  const [datasets, setDatasets] = useState<DatasetSummary[]>([]);
  const [datasetName, setDatasetName] = useState('golden');
  const [format, setFormat] = useState<'jsonl' | 'csv'>('jsonl');
  const [content, setContent] = useState(SAMPLE_DATASET.join('\n'));
  const [datasetVersionId, setDatasetVersionId] = useState<string | null>(null);
  const [datasetDigest, setDatasetDigest] = useState<string | null>(null);

  // -- step 3: run --------------------------------------------------------
  const [metrics, setMetrics] = useState<MetricSpec[]>([]);
  const [chosen, setChosen] = useState<string[]>(['status.ok', 'output.exact', 'facts.covered']);
  const [metricQuery, setMetricQuery] = useState('');
  const [concurrency, setConcurrency] = useState(3);
  const [retries, setRetries] = useState(1);
  const [costCap, setCostCap] = useState('');
  const [confirmed, setConfirmed] = useState(false);

  // -- step 4: result -----------------------------------------------------
  const [run, setRun] = useState<RunDetail | null>(null);
  const [cases, setCases] = useState<CaseRow[]>([]);
  const [expanded, setExpanded] = useState<string | null>(null);
  const poll = useRef<ReturnType<typeof setTimeout> | null>(null);

  const loadTargets = useCallback(async () => {
    const result = await call<{ items: TargetSummary[] }>('GET', 'v1/targets');
    if (result.ok) setTargets(result.data.items);
  }, []);

  const loadDatasets = useCallback(async () => {
    const result = await call<{ items: DatasetSummary[] }>('GET', 'v1/datasets');
    if (result.ok) setDatasets(result.data.items);
  }, []);

  useEffect(() => {
    void loadTargets();
    void loadDatasets();
    void call<{ items: MetricSpec[] }>('GET', 'v1/metrics').then((result) => {
      if (result.ok) setMetrics(result.data.items ?? []);
    });
  }, [loadTargets, loadDatasets]);

  const stopPolling = useCallback(() => {
    if (poll.current) clearTimeout(poll.current);
    poll.current = null;
  }, []);

  useEffect(() => stopPolling, [stopPolling]);

  const refreshRun = useCallback(async (runId: string) => {
    const [detail, rows] = await Promise.all([
      call<RunDetail>('GET', `v1/runs/${runId}`),
      call<{ items: CaseRow[] }>('GET', `v1/runs/${runId}/cases`),
    ]);
    if (detail.ok) setRun(detail.data);
    if (rows.ok) setCases(rows.data.items);
    const status = detail.ok ? detail.data.status : 'failed';
    if (status === 'queued' || status === 'running') {
      poll.current = setTimeout(() => void refreshRun(runId), 700);
    }
  }, []);

  // -- actions ------------------------------------------------------------
  async function createTarget() {
    setBusy(true);
    setError(null);
    setProbe(null);
    const config =
      connectorKind === 'http_json'
        ? { url, method: 'POST', body: { input: '{{input}}' }, response: mapping }
        : connectorKind === 'mcp'
          ? { url, ...(mcpTool.trim() ? { tool: mcpTool.trim() } : {}) }
          : { url };
    const created = await call<{ id: string; versions: { id: string }[] }>('POST', 'v1/targets', {
      name: targetName,
      environment,
      connectorKind,
      config,
    });
    setBusy(false);
    if (!created.ok) {
      setError(created.error);
      return;
    }
    setTargetId(created.data.id);
    setTargetVersionId(created.data.versions?.[0]?.id ?? null);
    await loadTargets();
    const detail = await call<{ versions: { id: string; version: number }[] }>(
      'GET',
      `v1/targets/${created.data.id}`,
    );
    if (detail.ok && detail.data.versions.length) {
      const latest = detail.data.versions[detail.data.versions.length - 1];
      setTargetVersionId(latest.id);
    }
  }

  async function probeTarget() {
    if (!targetId) return;
    setBusy(true);
    const result = await call<ProbeResult>('POST', `v1/targets/${targetId}/probe`, {
      input: 'How long do refunds take?',
    });
    setBusy(false);
    if (result.ok) setProbe(result.data);
    else setError(result.error);
  }

  async function importDataset() {
    setBusy(true);
    setError(null);
    const created = await call<{
      id: string;
      digest: string;
      version: { id: string; version: number };
    }>('POST', 'v1/datasets', { name: datasetName, format, content });
    setBusy(false);
    if (!created.ok) {
      setError(created.error);
      return;
    }
    setDatasetVersionId(created.data.version.id);
    setDatasetDigest(created.data.digest);
    await loadDatasets();
  }

  async function startRun() {
    if (!datasetVersionId || !targetVersionId) return;
    setBusy(true);
    setError(null);
    const result = await call<RunDetail>('POST', 'v1/runs', {
      datasetVersionId,
      targetVersionId,
      metrics: chosen,
      concurrency,
      retries,
      ...(costCap.trim() ? { costCapUsd: Number(costCap) } : {}),
      ...(environment === 'sandbox' ? {} : { confirmSideEffects: confirmed }),
    });
    setBusy(false);
    if (!result.ok) {
      setError(result.error);
      return;
    }
    setStep(4);
    setRun(result.data);
    await refreshRun(result.data.id);
  }

  async function cancelRun() {
    if (!run) return;
    stopPolling();
    const result = await call<RunDetail>('POST', `v1/runs/${run.id}/cancel`);
    if (result.ok) await refreshRun(run.id);
  }

  const needsConfirmation = environment !== 'sandbox';
  const canRun =
    Boolean(datasetVersionId && targetVersionId && chosen.length) &&
    (!needsConfirmation || confirmed);
  const chosenSpecs = useMemo(
    () => metrics.filter((metric) => chosen.includes(metric.id)),
    [metrics, chosen],
  );

  // -- selection-menu derivations (v0.5.0 stage F) ---------------------------
  const fieldsPresent = useMemo(() => datasetFieldsIn(content, format), [content, format]);
  const caseCount = useMemo(() => datasetCaseCount(content, format), [content, format]);
  const probeLevel = probe?.level ?? null;
  /** Why a metric cannot run as configured — or null. Drives the grey-out. */
  const unavailableReason = useCallback(
    (metric: MetricSpec): string | null => {
      if (probeLevel && (LEVEL_ORDER[probeLevel] ?? 0) < (LEVEL_ORDER[metric.requiresLevel] ?? 0)) {
        return `needs an ${metric.requiresLevel} reply; the probe saw ${probeLevel}`;
      }
      const missing = (metric.datasetFields ?? []).filter((f) => !fieldsPresent.has(f));
      if (missing.length > 0) return `needs ${missing.join(', ')} in the dataset`;
      return null;
    },
    [probeLevel, fieldsPresent],
  );
  const runnableIds = useMemo(
    () => metrics.filter((m) => unavailableReason(m) === null).map((m) => m.id),
    [metrics, unavailableReason],
  );
  const recommendedIds = useMemo(
    () =>
      new Set(
        metrics
          .filter((m) => (m.datasetFields ?? []).length > 0 && unavailableReason(m) === null)
          .map((m) => m.id),
      ),
    [metrics, unavailableReason],
  );
  const applyPreset = useCallback(
    (ids: string[]) => {
      const runnable = new Set(runnableIds);
      setChosen(ids.filter((id) => runnable.has(id)));
    },
    [runnableIds],
  );
  const visibleGroups = useMemo(() => {
    const q = metricQuery.trim().toLowerCase();
    const filtered = metrics.filter(
      (m) =>
        !q ||
        [m.id, m.summary, m.definition ?? '', m.group ?? ''].join(' ').toLowerCase().includes(q),
    );
    const byGroup = new Map<string, MetricSpec[]>();
    for (const m of filtered) {
      const group = m.group ?? 'other';
      const arr = byGroup.get(group) ?? [];
      arr.push(m);
      byGroup.set(group, arr);
    }
    const rank = (group: string) => {
      const i = GROUP_ORDER.indexOf(group);
      return i === -1 ? GROUP_ORDER.length : i;
    };
    return [...byGroup.entries()].sort(([a], [b]) => rank(a) - rank(b) || a.localeCompare(b));
  }, [metrics, metricQuery]);
  const judgeMetricCount = chosenSpecs.filter(
    (m) => m.cost === 'model' || m.requiresModelKey,
  ).length;
  const judgeCalls = judgeMetricCount * caseCount;

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-xl font-semibold tracking-tight">Evaluate a target</h1>
        <p className="text-sm text-muted-foreground">
          Four steps: describe how to call your system, upload a golden dataset, run it, read the
          evidence per case.
        </p>
      </div>

      <ol className="flex flex-wrap gap-2 text-xs">
        {['Target', 'Dataset', 'Run', 'Result'].map((label, index) => {
          const value = (index + 1) as Step;
          return (
            <li key={label}>
              <button
                type="button"
                onClick={() => setStep(value)}
                className={`rounded-md border px-3 py-1.5 ${
                  step === value
                    ? 'border-primary bg-accent text-accent-foreground'
                    : 'border-border text-muted-foreground'
                }`}
              >
                {value}. {label}
              </button>
            </li>
          );
        })}
      </ol>

      {error ? <ErrorPanel error={error} /> : null}

      {step === 1 ? (
        <section className="space-y-4 rounded-lg border border-border p-4">
          <h2 className="font-medium">1 · How should TraceLab call it?</h2>
          <div className="grid gap-3 sm:grid-cols-2">
            <Field label="Name">
              <input
                className={INPUT}
                value={targetName}
                onChange={(e) => setTargetName(e.target.value)}
              />
            </Field>
            <Field label="Environment">
              <select
                className={INPUT}
                value={environment}
                onChange={(e) => setEnvironment(e.target.value as (typeof ENVIRONMENTS)[number])}
              >
                {ENVIRONMENTS.map((value) => (
                  <option key={value} value={value}>
                    {value}
                  </option>
                ))}
              </select>
            </Field>
            <Field label="Connector">
              <select
                className={INPUT}
                value={connectorKind}
                onChange={(e) =>
                  setConnectorKind(e.target.value as (typeof CONNECTORS)[number]['id'])
                }
              >
                {CONNECTORS.map((connector) => (
                  <option key={connector.id} value={connector.id}>
                    {connector.label}
                  </option>
                ))}
              </select>
            </Field>
            <Field label="Endpoint URL">
              <input className={INPUT} value={url} onChange={(e) => setUrl(e.target.value)} />
            </Field>
            {connectorKind === 'mcp' ? (
              <Field label="Tool (optional)">
                <input
                  className={INPUT}
                  value={mcpTool}
                  placeholder="default tool for every case"
                  onChange={(e) => setMcpTool(e.target.value)}
                />
              </Field>
            ) : null}
          </div>

          {connectorKind === 'http_json' ? (
            <div>
              <div className="mb-2 text-sm text-muted-foreground">
                Where the answer lives in your reply. JSONPath; a field you leave blank is not read,
                and the run then reports a lower observability level instead of guessing.
              </div>
              <div className="grid gap-2 sm:grid-cols-3">
                {Object.keys(DEMO_MAPPING).map((key) => (
                  <Field key={key} label={key}>
                    <input
                      className={INPUT}
                      value={mapping[key] ?? ''}
                      onChange={(e) => setMapping({ ...mapping, [key]: e.target.value })}
                    />
                  </Field>
                ))}
              </div>
            </div>
          ) : null}

          {needsConfirmation ? (
            <div className="rounded-md border border-amber-500/40 bg-amber-500/10 p-3 text-sm">
              <strong>{environment}</strong> is not a sandbox. A run here will call the real system
              and may trigger real side effects — orders, emails, spend. You will be asked to
              confirm again before the run starts.
            </div>
          ) : null}

          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              className={BUTTON}
              disabled={busy}
              onClick={() => void createTarget()}
            >
              Register target
            </button>
            <button
              type="button"
              className={BUTTON}
              disabled={busy || !targetId}
              onClick={() => void probeTarget()}
            >
              Test connection
            </button>
            {targetId ? (
              <span className="mono text-xs text-muted-foreground">{targetId}</span>
            ) : null}
            {targetId ? (
              <button type="button" className={BUTTON} onClick={() => setStep(2)}>
                Next: dataset →
              </button>
            ) : null}
          </div>

          {probe ? <ProbePanel probe={probe} /> : null}

          {targets.length ? (
            <p className="text-xs text-muted-foreground">
              {targets.length} target{targets.length === 1 ? '' : 's'} in this project:{' '}
              {targets
                .map(
                  (target) => `${target.name} (${target.environment}, v${target.currentVersion})`,
                )
                .join(', ')}
            </p>
          ) : null}
        </section>
      ) : null}

      {step === 2 ? (
        <section className="space-y-4 rounded-lg border border-border p-4">
          <h2 className="font-medium">2 · What should it have answered?</h2>
          <div className="grid gap-3 sm:grid-cols-2">
            <Field label="Dataset name">
              <input
                className={INPUT}
                value={datasetName}
                onChange={(e) => setDatasetName(e.target.value)}
              />
            </Field>
            <Field label="Format">
              <select
                className={INPUT}
                value={format}
                onChange={(e) => setFormat(e.target.value as 'jsonl' | 'csv')}
              >
                <option value="jsonl">JSONL</option>
                <option value="csv">CSV</option>
              </select>
            </Field>
          </div>
          <Field
            label={format === 'jsonl' ? 'One JSON object per line' : 'Header row, comma separated'}
          >
            <textarea
              className={`${INPUT} h-40 font-mono text-xs`}
              value={content}
              onChange={(e) => setContent(e.target.value)}
            />
          </Field>
          <p className="text-xs text-muted-foreground">
            Fields: <code>input</code>, <code>expectedOutput</code>, <code>expectedTools</code>,{' '}
            <code>expectedFacts</code>, <code>expectedContext</code>, <code>expectedToolCalls</code>
            , <code>expectedRefusal</code>, <code>tags</code>. A bad line refuses the whole file and
            names the line — a half-imported dataset is worse than none.
          </p>
          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              className={BUTTON}
              disabled={busy}
              onClick={() => void importDataset()}
            >
              Import dataset
            </button>
            {datasetVersionId ? (
              <button type="button" className={BUTTON} onClick={() => setStep(3)}>
                Next: run →
              </button>
            ) : null}
            {datasetDigest ? (
              <span className="mono text-xs text-muted-foreground">
                digest {datasetDigest.slice(0, 12)}…
              </span>
            ) : null}
          </div>
          {datasets.length ? (
            <p className="text-xs text-muted-foreground">
              Existing:{' '}
              {datasets
                .map(
                  (dataset) =>
                    `${dataset.name} v${dataset.currentVersion} (${dataset.itemCount} items)`,
                )
                .join(', ')}
            </p>
          ) : null}
        </section>
      ) : null}

      {step === 3 ? (
        <section className="space-y-4 rounded-lg border border-border p-4">
          <h2 className="font-medium">3 · What counts as good?</h2>
          <div className="flex flex-wrap items-center gap-2">
            <input
              className={`${INPUT} max-w-xs`}
              value={metricQuery}
              onChange={(e) => setMetricQuery(e.target.value)}
              placeholder="Search metrics…"
              aria-label="Search metrics"
            />
            {Object.entries(PRESETS).map(([name, ids]) => (
              <button key={name} type="button" className={BUTTON} onClick={() => applyPreset(ids)}>
                {name}
              </button>
            ))}
            <button type="button" className={BUTTON} onClick={() => setChosen(runnableIds)}>
              Recommended for this setup
            </button>
          </div>
          <p className="text-xs text-muted-foreground">
            Greyed metrics cannot run as configured — the reason is on the row. “Recommended”
            follows your dataset fields and the evidence level the probe saw (
            {probeLevel ?? 'no probe yet'}). Hover a metric for its definition and formula.
          </p>
          {visibleGroups.map(([group, groupMetrics]) => (
            <div key={group} className="space-y-2">
              <h3 className="text-xs font-medium uppercase tracking-wide text-muted-foreground">
                {GROUP_LABELS[group] ?? group}
              </h3>
              {groupMetrics.map((metric) => {
                const reason = unavailableReason(metric);
                return (
                  <label
                    key={metric.id}
                    className={`flex items-start gap-2 text-sm ${reason ? 'opacity-50' : ''}`}
                    title={[metric.definition, metric.formula, ...(metric.limits ?? [])]
                      .filter(Boolean)
                      .join('\n')}
                  >
                    <input
                      type="checkbox"
                      className="mt-1"
                      disabled={reason !== null}
                      checked={chosen.includes(metric.id)}
                      onChange={(e) =>
                        setChosen((current) =>
                          e.target.checked
                            ? [...current, metric.id]
                            : current.filter((id) => id !== metric.id),
                        )
                      }
                    />
                    <span>
                      <span className="mono">{metric.id}</span>{' '}
                      <span className="text-muted-foreground">{metric.summary}</span>{' '}
                      <span className="pill">{metric.kind}</span>{' '}
                      <span className="pill">{metric.requiresLevel}</span>{' '}
                      {metric.cost === 'model' ? <span className="pill">judge call</span> : null}
                      {recommendedIds.has(metric.id) ? (
                        <span className="pill">recommended</span>
                      ) : null}
                      {reason ? <span className="text-amber-500"> — {reason}</span> : null}
                    </span>
                  </label>
                );
              })}
            </div>
          ))}
          {visibleGroups.length === 0 ? (
            <p className="text-sm text-muted-foreground">No metrics match “{metricQuery}”.</p>
          ) : null}
          <div className="grid gap-3 sm:grid-cols-3">
            <Field label="Concurrency">
              <input
                className={INPUT}
                type="number"
                min={1}
                max={32}
                value={concurrency}
                onChange={(e) => setConcurrency(Number(e.target.value))}
              />
            </Field>
            <Field label="Retries (retryable errors only)">
              <input
                className={INPUT}
                type="number"
                min={0}
                max={5}
                value={retries}
                onChange={(e) => setRetries(Number(e.target.value))}
              />
            </Field>
            <Field label="Cost cap (USD, optional)">
              <input
                className={INPUT}
                value={costCap}
                onChange={(e) => setCostCap(e.target.value)}
                placeholder="0.50"
              />
            </Field>
          </div>

          <div className="rounded-md border border-amber-500/40 bg-amber-500/10 p-3 text-sm">
            A run calls your target for real. In <strong>sandbox</strong> that is harmless; in{' '}
            <strong>dev</strong>, <strong>staging</strong> or <strong>production</strong> it can
            place orders, send messages or spend money.
            {needsConfirmation ? (
              <label className="mt-2 flex items-center gap-2">
                <input
                  type="checkbox"
                  checked={confirmed}
                  onChange={(e) => setConfirmed(e.target.checked)}
                />
                I understand this will call <span className="mono">{url}</span> for real.
              </label>
            ) : null}
          </div>

          <p className="text-xs text-muted-foreground">
            Estimated before running:{' '}
            {judgeCalls === 0
              ? 'no judge calls'
              : `≈${judgeCalls} judge calls (${caseCount} cases × ${judgeMetricCount} model-graded)`}
            {' · '}deterministic metrics are free · the target's own calls may cost (see the cost
            cap).
          </p>

          {chosenSpecs.some((metric) => metric.requiresModelKey) ? (
            <p className="text-xs text-muted-foreground">
              Judge metrics need <code>TRACELAB_JUDGE_API_KEY</code> in the API environment; without
              it the run is refused rather than scored at zero.
            </p>
          ) : null}

          <button
            type="button"
            className={BUTTON}
            disabled={busy || !canRun}
            onClick={() => void startRun()}
          >
            Start run
          </button>
          {!canRun && needsConfirmation && !confirmed ? (
            <p className="text-xs text-amber-500">Confirmation is required for this environment.</p>
          ) : null}
        </section>
      ) : null}

      {step === 4 && run ? (
        <section className="space-y-4 rounded-lg border border-border p-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h2 className="font-medium">4 · What happened, case by case</h2>
            <div className="flex items-center gap-2">
              <span className="pill">{run.status}</span>
              <span className="pill">{run.level}</span>
              <span className="mono text-xs text-muted-foreground">{run.id}</span>
              {run.status === 'running' || run.status === 'queued' ? (
                <button type="button" className={BUTTON} onClick={() => void cancelRun()}>
                  Cancel
                </button>
              ) : null}
            </div>
          </div>

          <p className="text-sm text-muted-foreground">
            {run.completedCases}/{run.totalCases} completed · {run.failedCases} failed ·{' '}
            {run.errorCases} errors · ${run.totalCostUsd.toFixed(4)}
          </p>
          {run.warning ? (
            <div className="rounded-md border border-amber-500/40 bg-amber-500/10 p-3 text-sm">
              {run.warning}
              {run.confirmedSideEffects ? ' (confirmed)' : ''}
            </div>
          ) : null}

          <CoverageTable rows={run.coverage.metrics} />

          <div className="space-y-2">
            {cases.map((row) => (
              <CaseCard
                key={row.id}
                row={row}
                open={expanded === row.id}
                onToggle={() => setExpanded(expanded === row.id ? null : row.id)}
              />
            ))}
          </div>
        </section>
      ) : null}
    </div>
  );
}

const INPUT =
  'h-9 w-full rounded-md border border-border bg-transparent px-2 text-sm outline-none focus:border-primary';
const BUTTON =
  'rounded-md border border-border px-3 py-1.5 text-sm transition-colors hover:bg-accent disabled:opacity-50';

function Field({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    // biome-ignore lint/a11y/noLabelWithoutControl: every call site passes exactly one form control as children; the wrapper exists to label it.
    <label className="block space-y-1">
      <span className="text-xs text-muted-foreground">{label}</span>
      {children}
    </label>
  );
}

function ErrorPanel({ error }: { error: ApiError }) {
  const confirmation = error.error === 'confirmation_required';
  return (
    <div className="rounded-md border border-destructive/50 bg-destructive/10 p-3 text-sm">
      <div className="font-medium">
        {confirmation ? 'This target needs confirmation' : (error.error ?? 'Request failed')}
      </div>
      {error.message ? <div className="text-muted-foreground">{error.message}</div> : null}
      {error.issues?.length ? (
        <ul className="mt-2 list-disc pl-5 text-xs text-muted-foreground">
          {error.issues.map((issue, index) => (
            <li key={`${issue.path}-${index}`}>
              {issue.line ? `line ${issue.line}: ` : ''}
              <span className="mono">{issue.path}</span> — {issue.message}
            </li>
          ))}
        </ul>
      ) : null}
    </div>
  );
}

function ProbePanel({ probe }: { probe: ProbeResult }) {
  return (
    <div
      className={`rounded-md border p-3 text-sm ${
        probe.ok
          ? 'border-emerald-500/40 bg-emerald-500/10'
          : 'border-destructive/50 bg-destructive/10'
      }`}
    >
      <div className="font-medium">
        {probe.ok ? 'The target answered' : `The target did not answer (${probe.errorClass})`}
      </div>
      {probe.outputText ? <div className="mono mt-1 text-xs">{probe.outputText}</div> : null}
      {probe.message ? <div className="text-xs text-muted-foreground">{probe.message}</div> : null}
    </div>
  );
}

function CoverageTable({ rows }: { rows: CoverageRow[] }) {
  if (!rows.length) return null;
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-sm">
        <thead className="text-xs text-muted-foreground">
          <tr className="border-b border-border text-left">
            <th className="py-2 pr-3">metric</th>
            <th className="py-2 pr-3">mean</th>
            <th className="py-2 pr-3">measured</th>
            <th className="py-2 pr-3">passed</th>
            <th className="py-2 pr-3">failed</th>
            <th className="py-2">unavailable</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => (
            <tr key={row.metric} className="border-b border-border/60">
              <td className="py-2 pr-3">
                <span className="mono">{row.metric}</span>{' '}
                {row.kind === 'model_graded' ? <span className="pill">judge</span> : null}
              </td>
              <td className="py-2 pr-3 tabular-nums">
                {row.mean === null ? (
                  <span className="text-muted-foreground">n/a</span>
                ) : (
                  row.mean.toFixed(2)
                )}
              </td>
              <td className="py-2 pr-3 tabular-nums">{row.measured}</td>
              <td className="py-2 pr-3 tabular-nums text-emerald-500">{row.passed}</td>
              <td className="py-2 pr-3 tabular-nums text-destructive">{row.failed}</td>
              <td className="py-2 tabular-nums">
                {row.unavailable ? (
                  <span
                    className="cursor-help text-muted-foreground"
                    title={row.reasons
                      .map((reason) => `${reason.count}× ${reason.reason}`)
                      .join('\n')}
                  >
                    {row.unavailable}
                  </span>
                ) : (
                  '0'
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      <p className="mt-2 text-xs text-muted-foreground">
        A mean is over measured cases only. <span className="mono">n/a</span> means the metric could
        not run on any case — that is not the same as every case scoring zero.
      </p>
    </div>
  );
}

function ScoreCell({ score }: { score: ScoreRow }) {
  if (score.value === null) {
    return (
      <span className="pill" title={score.unavailableReason ?? ''}>
        {score.metric}: unavailable
      </span>
    );
  }
  const tone = score.passed ? 'text-emerald-500' : 'text-destructive';
  return (
    <span className={`mono text-xs ${tone}`} title={score.reason ?? ''}>
      {score.metric} {score.value.toFixed(2)}
    </span>
  );
}

function CaseCard({ row, open, onToggle }: { row: CaseRow; open: boolean; onToggle: () => void }) {
  return (
    <div className="rounded-md border border-border">
      <button
        type="button"
        onClick={onToggle}
        className="flex w-full flex-wrap items-center gap-2 p-3 text-left text-sm hover:bg-accent/40"
      >
        <span className="mono text-xs text-muted-foreground">#{row.lineNo}</span>
        <span
          className={`pill ${row.status === 'succeeded' ? 'ok' : row.status === 'error' ? 'error' : ''}`}
        >
          {row.status}
        </span>
        <span className="pill">{row.level}</span>
        <span className="min-w-0 flex-1 truncate">
          {typeof row.input === 'string' ? row.input : JSON.stringify(row.input)}
        </span>
        <span className="flex flex-wrap gap-2">
          {row.scores.map((score) => (
            <ScoreCell key={score.metric} score={score} />
          ))}
        </span>
      </button>
      {open ? (
        <div className="space-y-2 border-t border-border p-3 text-xs">
          <div>
            <div className="text-muted-foreground">expected</div>
            <div className="mono whitespace-pre-wrap">{formatValue(row.expectedOutput)}</div>
          </div>
          <div>
            <div className="text-muted-foreground">output</div>
            <div className="mono whitespace-pre-wrap">
              {row.outputText ?? formatValue(row.output)}
            </div>
          </div>
          {row.toolCalls.length ? (
            <div>
              <div className="text-muted-foreground">tool calls</div>
              <div className="mono">{row.toolCalls.map((tool) => tool.name).join(', ')}</div>
            </div>
          ) : null}
          {row.errorClass ? (
            <div className="text-destructive">
              {row.errorClass}: {row.errorMessage}
            </div>
          ) : null}
          <div className="grid gap-1">
            {row.scores.map((score) => (
              <div key={score.metric} className="flex flex-wrap gap-2">
                <span className="mono w-40">{score.metric}</span>
                <span className="tabular-nums">
                  {score.value === null ? 'unavailable' : score.value.toFixed(2)}
                </span>
                <span className="text-muted-foreground">
                  {score.value === null ? score.unavailableReason : score.reason}
                </span>
                {Object.keys(score.provenance).length && score.kind === 'model_graded' ? (
                  <span className="mono text-[10px] text-muted-foreground">
                    {String(score.provenance.model ?? '')} ·{' '}
                    {String(score.provenance.promptVersion ?? '')}
                  </span>
                ) : null}
              </div>
            ))}
          </div>
        </div>
      ) : null}
    </div>
  );
}

function formatValue(value: unknown): string {
  if (value === null || value === undefined) return '—';
  if (typeof value === 'string') return value;
  return JSON.stringify(value, null, 2);
}
