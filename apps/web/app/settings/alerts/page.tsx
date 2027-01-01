'use client';

/**
 * Alert rules (#7): threshold rules over project windows with HMAC-signed
 * webhook delivery. CRUD + test-fire + delivery history, through the
 * /api/eval proxy like every other settings surface (admin role enforced
 * by the API; the page surfaces its 403s).
 *
 * The signing secret is shown exactly once — in the create/rotate
 * response — because the server seals it at rest and never reads it back.
 * Rules also evaluate automatically when runs finish; "Evaluate now"
 * forces a pass over the current windows.
 */
import { useCallback, useEffect, useState } from 'react';

import { Badge } from '@/components/ui/badge';
import { Card } from '@/components/ui/card';
import { errorText, sessionCall, type ApiErrorBody } from '@/lib/session';

interface AlertRule {
  id: string;
  name: string;
  metricKind: string;
  metricName: string | null;
  comparator: string;
  threshold: number;
  windowMinutes: number;
  webhookUrl: string;
  enabled: boolean;
  hasSigningSecret: boolean;
  signingSecret?: string;
  lastFiredAt: string | null;
}

interface AlertDelivery {
  id: string;
  ruleId: string;
  kind: string;
  value: number | null;
  status: string;
  attempts: number;
  lastStatusCode: number | null;
  error: string | null;
  firedAt: string | null;
}

interface RuleDraft {
  name: string;
  metricKind: string;
  metricName: string;
  comparator: string;
  threshold: string;
  windowMinutes: string;
  webhookUrl: string;
  signingSecret: string;
  enabled: boolean;
}

const EMPTY_DRAFT: RuleDraft = {
  name: '',
  metricKind: 'error_rate',
  metricName: '',
  comparator: 'gt',
  threshold: '0.1',
  windowMinutes: '60',
  webhookUrl: '',
  signingSecret: '',
  enabled: true,
};

const METRIC_KINDS = [
  { value: 'error_rate', label: 'error_rate — failed share of finished runs' },
  { value: 'p95_latency', label: 'p95_latency — span p95, ms' },
  { value: 'spend', label: 'spend — run cost in the window, USD' },
  { value: 'score_avg', label: 'score_avg — mean of one metric' },
];

function fmtTime(iso: string | null): string {
  return iso ? iso.slice(0, 16).replace('T', ' ') : '—';
}

export default function AlertsSettingsPage() {
  const [rules, setRules] = useState<AlertRule[]>([]);
  const [deliveries, setDeliveries] = useState<AlertDelivery[]>([]);
  const [draft, setDraft] = useState<RuleDraft>(EMPTY_DRAFT);
  const [editingId, setEditingId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [onceSecret, setOnceSecret] = useState<{ rule: string; secret: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const [confirmDeleteId, setConfirmDeleteId] = useState<string | null>(null);

  const refresh = useCallback(async () => {
    const [rulesResult, deliveriesResult] = await Promise.all([
      sessionCall<{ items: AlertRule[] }>('GET', 'v1/alerts/rules'),
      sessionCall<{ items: AlertDelivery[] }>('GET', 'v1/alerts/deliveries?limit=50'),
    ]);
    if (!rulesResult.ok) {
      setError(errorText(rulesResult.error));
      return;
    }
    if (!deliveriesResult.ok) {
      setError(errorText(deliveriesResult.error));
      return;
    }
    setRules(rulesResult.data.items);
    setDeliveries(deliveriesResult.data.items);
    setError(null);
  }, []);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  const set = (patch: Partial<RuleDraft>) => setDraft((d) => ({ ...d, ...patch }));

  function startEdit(rule: AlertRule) {
    setEditingId(rule.id);
    setDraft({
      name: rule.name,
      metricKind: rule.metricKind,
      metricName: rule.metricName ?? '',
      comparator: rule.comparator,
      threshold: String(rule.threshold),
      windowMinutes: String(rule.windowMinutes),
      webhookUrl: rule.webhookUrl,
      signingSecret: '',
      enabled: rule.enabled,
    });
    setNotice(null);
  }

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    const threshold = Number(draft.threshold);
    const windowMinutes = Number(draft.windowMinutes);
    if (!Number.isFinite(threshold) || !Number.isFinite(windowMinutes)) {
      setError('Threshold and window must be numbers.');
      return;
    }
    const body: Record<string, unknown> = {
      name: draft.name,
      metricKind: draft.metricKind,
      metricName: draft.metricKind === 'score_avg' ? draft.metricName : null,
      comparator: draft.comparator,
      threshold,
      windowMinutes,
      webhookUrl: draft.webhookUrl,
      enabled: draft.enabled,
    };
    if (draft.signingSecret.trim()) body.signingSecret = draft.signingSecret.trim();

    setBusy(true);
    setError(null);
    const result = editingId
      ? await sessionCall<AlertRule>('PUT', `v1/alerts/rules/${editingId}`, body)
      : await sessionCall<AlertRule>('POST', 'v1/alerts/rules', body);
    setBusy(false);
    if (!result.ok) {
      setError(errorText(result.error));
      return;
    }
    if (result.data.signingSecret) {
      setOnceSecret({ rule: result.data.name, secret: result.data.signingSecret });
    }
    setNotice(
      editingId ? `Rule ${result.data.name} updated.` : `Rule ${result.data.name} created.`,
    );
    setEditingId(null);
    setDraft(EMPTY_DRAFT);
    await refresh();
  }

  async function act(
    label: string,
    run: () => Promise<{ ok: true } | { ok: false; error: ApiErrorBody }>,
  ) {
    setBusy(true);
    setError(null);
    setNotice(null);
    const result = await run();
    setBusy(false);
    if (!result.ok) {
      setError(errorText(result.error));
      return;
    }
    setNotice(label);
    await refresh();
  }

  const inputClass =
    'rounded-md border border-border bg-background px-2 py-1.5 text-sm text-foreground';

  return (
    <div className="space-y-4">
      <div>
        <h1 className="text-xl font-semibold tracking-tight">Alerts</h1>
        <p className="mt-1 text-sm text-muted-foreground">
          Threshold rules over project windows, delivered to a webhook with an HMAC signature
          (header <span className="font-mono">X-Tracelab-Signature: sha256=…</span>). Evaluation is
          idempotent per window — a rule fires at most once per window.
        </p>
      </div>

      {error ? <p className="text-sm text-destructive">{error}</p> : null}
      {notice ? <p className="text-sm text-muted-foreground">{notice}</p> : null}
      {onceSecret ? (
        <Card className="border-destructive/40 p-4">
          <p className="text-sm">
            <strong>Signing secret for “{onceSecret.rule}” — shown once, copy it now:</strong>
          </p>
          <p className="mt-1 break-all font-mono text-sm">{onceSecret.secret}</p>
          <button
            type="button"
            className="mt-2 rounded-md border border-border px-2.5 py-1 text-xs hover:bg-accent"
            onClick={() => setOnceSecret(null)}
          >
            I&apos;ve saved it
          </button>
        </Card>
      ) : null}

      <Card className="overflow-hidden">
        <div className="flex items-center justify-between px-4 pt-3">
          <h2 className="text-sm font-semibold">Rules</h2>
          <button
            type="button"
            disabled={busy}
            className="rounded-md border border-border px-2.5 py-1 text-xs hover:bg-accent disabled:opacity-50"
            onClick={() =>
              void act('Evaluation pass complete; deliveries refreshed.', async () => {
                const result = await sessionCall<{ fired: AlertDelivery[] }>(
                  'POST',
                  'v1/alerts/evaluate',
                  {},
                );
                return result;
              })
            }
          >
            Evaluate now
          </button>
        </div>
        {rules.length === 0 ? (
          <p className="px-4 py-3 text-sm text-muted-foreground">No rules yet. Create one below.</p>
        ) : (
          <table className="mt-2 w-full text-sm">
            <thead>
              <tr className="border-b border-border/60 text-left text-[11px] uppercase tracking-wide text-muted-foreground">
                <th className="px-4 py-2 font-medium">Rule</th>
                <th className="px-4 py-2 font-medium">Condition</th>
                <th className="px-4 py-2 font-medium">Window</th>
                <th className="px-4 py-2 font-medium">Secret</th>
                <th className="px-4 py-2 font-medium">Last fired</th>
                <th className="px-4 py-2 font-medium">Actions</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-border/40">
              {rules.map((rule) => (
                <tr key={rule.id}>
                  <td className="px-4 py-2">
                    <div className="font-medium">{rule.name}</div>
                    <div className="text-xs text-muted-foreground">
                      {rule.enabled ? 'enabled' : 'disabled'} · {rule.webhookUrl}
                    </div>
                  </td>
                  <td className="px-4 py-2 font-mono text-xs">
                    {rule.metricKind}
                    {rule.metricName ? `(${rule.metricName})` : ''} {rule.comparator}{' '}
                    {rule.threshold}
                  </td>
                  <td className="px-4 py-2">{rule.windowMinutes} min</td>
                  <td className="px-4 py-2">
                    {rule.hasSigningSecret ? (
                      <Badge variant="success">sealed</Badge>
                    ) : (
                      <Badge variant="muted">unsigned</Badge>
                    )}
                  </td>
                  <td className="px-4 py-2">{fmtTime(rule.lastFiredAt)}</td>
                  <td className="px-4 py-2">
                    <div className="flex flex-wrap gap-1.5">
                      <button
                        type="button"
                        disabled={busy}
                        className="rounded-md border border-border px-2 py-1 text-xs hover:bg-accent disabled:opacity-50"
                        onClick={() =>
                          void act(`Test fired for “${rule.name}”; see deliveries.`, async () => {
                            return sessionCall('POST', `v1/alerts/rules/${rule.id}/test`, {});
                          })
                        }
                      >
                        Test fire
                      </button>
                      <button
                        type="button"
                        disabled={busy}
                        className="rounded-md border border-border px-2 py-1 text-xs hover:bg-accent disabled:opacity-50"
                        onClick={() =>
                          void act(
                            `“${rule.name}” ${rule.enabled ? 'disabled' : 'enabled'}.`,
                            async () => {
                              return sessionCall('PUT', `v1/alerts/rules/${rule.id}`, {
                                enabled: !rule.enabled,
                              });
                            },
                          )
                        }
                      >
                        {rule.enabled ? 'Disable' : 'Enable'}
                      </button>
                      <button
                        type="button"
                        disabled={busy}
                        className="rounded-md border border-border px-2 py-1 text-xs hover:bg-accent disabled:opacity-50"
                        onClick={() => startEdit(rule)}
                      >
                        Edit
                      </button>
                      {confirmDeleteId === rule.id ? (
                        <button
                          type="button"
                          disabled={busy}
                          className="rounded-md bg-destructive px-2 py-1 text-xs text-destructive-foreground disabled:opacity-50"
                          onClick={() =>
                            void act(`Rule “${rule.name}” deleted.`, async () => {
                              setConfirmDeleteId(null);
                              return sessionCall('DELETE', `v1/alerts/rules/${rule.id}`);
                            })
                          }
                        >
                          Confirm delete
                        </button>
                      ) : (
                        <button
                          type="button"
                          disabled={busy}
                          className="rounded-md border border-border px-2 py-1 text-xs text-destructive hover:bg-accent disabled:opacity-50"
                          onClick={() => setConfirmDeleteId(rule.id)}
                        >
                          Delete
                        </button>
                      )}
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Card>

      <Card className="p-4">
        <h2 className="text-sm font-semibold">{editingId ? 'Edit rule' : 'New rule'}</h2>
        <form onSubmit={(e) => void submit(e)} className="mt-3 grid gap-3 md:grid-cols-3">
          <label className="flex flex-col gap-1 text-xs text-muted-foreground">
            Name
            <input
              required
              value={draft.name}
              onChange={(e) => set({ name: e.target.value })}
              className={inputClass}
            />
          </label>
          <label className="flex flex-col gap-1 text-xs text-muted-foreground">
            Metric
            <select
              value={draft.metricKind}
              onChange={(e) => set({ metricKind: e.target.value })}
              className={inputClass}
            >
              {METRIC_KINDS.map((k) => (
                <option key={k.value} value={k.value}>
                  {k.label}
                </option>
              ))}
            </select>
          </label>
          {draft.metricKind === 'score_avg' ? (
            <label className="flex flex-col gap-1 text-xs text-muted-foreground">
              Metric name
              <input
                required
                value={draft.metricName}
                onChange={(e) => set({ metricName: e.target.value })}
                placeholder="judge.correctness"
                className={inputClass}
              />
            </label>
          ) : null}
          <label className="flex flex-col gap-1 text-xs text-muted-foreground">
            Comparator
            <select
              value={draft.comparator}
              onChange={(e) => set({ comparator: e.target.value })}
              className={inputClass}
            >
              <option value="gt">&gt;</option>
              <option value="gte">≥</option>
              <option value="lt">&lt;</option>
              <option value="lte">≤</option>
            </select>
          </label>
          <label className="flex flex-col gap-1 text-xs text-muted-foreground">
            Threshold
            <input
              required
              type="number"
              step="any"
              value={draft.threshold}
              onChange={(e) => set({ threshold: e.target.value })}
              className={inputClass}
            />
          </label>
          <label className="flex flex-col gap-1 text-xs text-muted-foreground">
            Window (minutes)
            <input
              required
              type="number"
              min={1}
              max={43200}
              value={draft.windowMinutes}
              onChange={(e) => set({ windowMinutes: e.target.value })}
              className={inputClass}
            />
          </label>
          <label className="flex flex-col gap-1 text-xs text-muted-foreground md:col-span-2">
            Webhook URL
            <input
              required
              type="url"
              value={draft.webhookUrl}
              onChange={(e) => set({ webhookUrl: e.target.value })}
              placeholder="https://hooks.example.com/tracelab"
              className={inputClass}
            />
          </label>
          <label className="flex flex-col gap-1 text-xs text-muted-foreground">
            Signing secret (optional)
            <input
              value={draft.signingSecret}
              onChange={(e) => set({ signingSecret: e.target.value })}
              placeholder={editingId ? 'leave blank to keep' : 'blank = server generates'}
              className={inputClass}
            />
          </label>
          <label className="flex items-center gap-2 pb-1 text-sm">
            <input
              type="checkbox"
              checked={draft.enabled}
              onChange={(e) => set({ enabled: e.target.checked })}
            />
            Enabled
          </label>
          <div className="flex items-end gap-2">
            <button
              type="submit"
              disabled={busy}
              className="rounded-md bg-primary px-3 py-1.5 text-sm font-medium text-primary-foreground disabled:opacity-50"
            >
              {editingId ? 'Save changes' : 'Create rule'}
            </button>
            {editingId ? (
              <button
                type="button"
                className="rounded-md border border-border px-3 py-1.5 text-sm hover:bg-accent"
                onClick={() => {
                  setEditingId(null);
                  setDraft(EMPTY_DRAFT);
                }}
              >
                Cancel edit
              </button>
            ) : null}
          </div>
        </form>
      </Card>

      <Card className="overflow-hidden">
        <h2 className="px-4 pt-3 text-sm font-semibold">Recent deliveries</h2>
        {deliveries.length === 0 ? (
          <p className="px-4 py-3 text-sm text-muted-foreground">No deliveries yet.</p>
        ) : (
          <table className="mt-2 w-full text-sm">
            <thead>
              <tr className="border-b border-border/60 text-left text-[11px] uppercase tracking-wide text-muted-foreground">
                <th className="px-4 py-2 font-medium">Rule</th>
                <th className="px-4 py-2 font-medium">Kind</th>
                <th className="px-4 py-2 font-medium">Status</th>
                <th className="px-4 py-2 font-medium">Value</th>
                <th className="px-4 py-2 font-medium">Attempts</th>
                <th className="px-4 py-2 font-medium">HTTP</th>
                <th className="px-4 py-2 font-medium">Fired</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-border/40">
              {deliveries.map((d) => {
                const rule = rules.find((r) => r.id === d.ruleId);
                return (
                  <tr key={d.id}>
                    <td className="px-4 py-2">{rule?.name ?? d.ruleId}</td>
                    <td className="px-4 py-2">{d.kind}</td>
                    <td className="px-4 py-2">
                      <Badge variant={d.status === 'delivered' ? 'success' : 'destructive'}>
                        {d.status}
                      </Badge>
                      {d.error ? (
                        <span className="ml-2 text-xs text-muted-foreground">{d.error}</span>
                      ) : null}
                    </td>
                    <td className="px-4 py-2">{d.value === null ? '—' : d.value}</td>
                    <td className="px-4 py-2">{d.attempts}</td>
                    <td className="px-4 py-2">{d.lastStatusCode ?? '—'}</td>
                    <td className="px-4 py-2">{fmtTime(d.firedAt)}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        )}
      </Card>
    </div>
  );
}
