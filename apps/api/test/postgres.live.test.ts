/**
 * Live PostgreSQL verification.
 *
 * These tests are opt-in: they run only when `TRACELAB_TEST_DATABASE_URL` is
 * set, and are skipped otherwise, so `npm test` stays hermetic. They exist
 * because the MemoryStore suite proves API behaviour but not the SQL.
 *
 *   TRACELAB_TEST_DATABASE_URL=postgres://… npx vitest run apps/api/test/postgres.live.test.ts
 *
 * The schema must already be applied (`db/migrations/0001_init.sql`).
 * Every row created here lives under a unique project id and is deleted in
 * `afterAll`, so the target database is left as it was found.
 */
import { afterAll, beforeAll, describe, expect, it } from 'vitest';
import { PostgresStore } from '../src/store-postgres.js';

const connectionString = process.env.TRACELAB_TEST_DATABASE_URL;
const live = connectionString ? describe : describe.skip;

const projectId = `livetest_${Date.now().toString(36)}`;
const otherProject = `${projectId}_other`;
const t0 = '2026-02-01T10:00:00.000Z';

function trace(id: string, overrides: Record<string, unknown> = {}) {
  return {
    id,
    projectId,
    name: 'chat-turn',
    timestamp: t0,
    sessionId: 'sess_live',
    userId: 'user_live',
    tags: ['prod', 'live'],
    input: { question: 'hello' },
    output: 'hi there',
    metadata: { channel: 'test' },
    release: 'r1',
    environment: 'test',
    spans: [
      {
        id: `${id}_root`,
        traceId: id,
        parentId: null,
        name: 'answer',
        type: 'llm' as const,
        startTime: t0,
        endTime: '2026-02-01T10:00:01.000Z',
        durationMs: 1000,
        status: 'ok' as const,
        level: 0,
        model: 'gpt-4o-mini',
        provider: 'openai',
        usage: { input: 100, output: 50, total: 150 },
        costUsd: 0.00025,
        attributes: { temperature: 0.2 },
      },
      {
        id: `${id}_tool`,
        traceId: id,
        parentId: `${id}_root`,
        name: 'lookup',
        type: 'tool' as const,
        startTime: '2026-02-01T10:00:00.200Z',
        endTime: '2026-02-01T10:00:00.900Z',
        durationMs: 700,
        status: 'ok' as const,
        level: 1,
      },
    ],
    ...overrides,
  };
}

live('PostgresStore (live database)', () => {
  let store: PostgresStore;

  beforeAll(async () => {
    store = new PostgresStore({ connectionString: connectionString as string });
    await store.init();
  });

  afterAll(async () => {
    if (!store) return;
    // Cascades to spans; scores and eval_runs are keyed by project.
    await store
      .raw('DELETE FROM traces WHERE project_id = ANY($1)', [[projectId, otherProject]])
      .catch(() => undefined);
    await store
      .raw('DELETE FROM scores WHERE project_id = ANY($1)', [[projectId, otherProject]])
      .catch(() => undefined);
    await store
      .raw('DELETE FROM eval_runs WHERE project_id = ANY($1)', [[projectId, otherProject]])
      .catch(() => undefined);
    await store.close();
  });

  it('init() connects and the schema is present', async () => {
    const rows = await store.raw<{ table_name: string }>(
      `SELECT table_name FROM information_schema.tables
        WHERE table_schema = 'public' AND table_type = 'BASE TABLE'`,
    );
    const names = rows.map((r) => r.table_name);
    for (const table of ['traces', 'spans', 'scores', 'eval_runs']) {
      expect(names).toContain(table);
    }
  });

  it('round-trips a trace with nested spans, preserving parentId and level', async () => {
    const input = trace('trc_live1');
    await store.upsertTrace(input as never);

    const found = await store.getTrace(projectId, 'trc_live1');
    expect(found).not.toBeNull();
    expect(found?.name).toBe('chat-turn');
    expect(found?.sessionId).toBe('sess_live');
    expect(found?.tags).toEqual(['prod', 'live']);
    expect(found?.spans).toHaveLength(2);

    const root = found?.spans.find((s) => s.id === 'trc_live1_root');
    const tool = found?.spans.find((s) => s.id === 'trc_live1_tool');
    expect(root?.parentId ?? null).toBeNull();
    expect(tool?.parentId).toBe('trc_live1_root');
    expect(tool?.level).toBe(1);
    expect(root?.usage).toEqual({ input: 100, output: 50, total: 150 });
    expect(root?.costUsd).toBeCloseTo(0.00025, 8);
    expect(Number.isNaN(Date.parse(found?.timestamp as string))).toBe(false);
  });

  it('upsert is idempotent and replaces spans rather than duplicating them', async () => {
    await store.upsertTrace(trace('trc_live1') as never);
    const found = await store.getTrace(projectId, 'trc_live1');
    expect(found?.spans).toHaveLength(2);
  });

  it('scopes reads by project and returns null across tenants', async () => {
    expect(await store.getTrace(otherProject, 'trc_live1')).toBeNull();
  });

  it('filters, searches and paginates the trace list', async () => {
    await store.upsertTrace(
      trace('trc_live2', {
        name: 'summarise-thread',
        timestamp: '2026-02-01T11:00:00.000Z',
        tags: ['batch'],
      }) as never,
    );
    await store.upsertTrace(
      trace('trc_live3', {
        name: 'chat-turn',
        timestamp: '2026-02-01T12:00:00.000Z',
        tags: [],
      }) as never,
    );

    const all = await store.listTraces({ projectId, limit: 50 });
    const ids = all.items.map((t) => t.id);
    expect(ids).toEqual(expect.arrayContaining(['trc_live1', 'trc_live2', 'trc_live3']));
    // Newest first.
    expect(ids.indexOf('trc_live3')).toBeLessThan(ids.indexOf('trc_live1'));

    const searched = await store.listTraces({ projectId, search: 'summarise', limit: 50 });
    expect(searched.items.map((t) => t.id)).toEqual(['trc_live2']);

    const tagged = await store.listTraces({ projectId, tags: ['prod'], limit: 50 });
    expect(tagged.items.every((t) => t.tags.includes('prod'))).toBe(true);

    const page1 = await store.listTraces({ projectId, limit: 2 });
    expect(page1.items).toHaveLength(2);
    expect(page1.nextCursor).not.toBeNull();
    const page2 = await store.listTraces({ projectId, limit: 2, cursor: page1.nextCursor });
    const overlap = page2.items.filter((t) => page1.items.some((p) => p.id === t.id));
    expect(overlap).toHaveLength(0);

    const none = await store.listTraces({ projectId: otherProject, limit: 5 });
    expect(none.items).toHaveLength(0);
  });

  it('stores and reads scores in the 0..1 range', async () => {
    await store.addScores([
      {
        id: 'scr_live1',
        projectId,
        traceId: 'trc_live1',
        spanId: 'trc_live1_root',
        name: 'groundedness',
        value: 0.875,
        dataType: 'numeric',
        comment: 'supported by retrieval',
        source: 'evaluator',
        evaluatorId: 'ev_groundedness',
        createdAt: t0,
      },
    ] as never);

    const scores = await store.listScores(projectId, 'trc_live1');
    expect(scores).toHaveLength(1);
    expect(scores[0]?.value).toBeCloseTo(0.875, 6);
    expect(scores[0]?.evaluatorId).toBe('ev_groundedness');
  });

  it('persists eval runs with results and summary intact', async () => {
    const run = {
      id: 'run_live1',
      projectId,
      name: 'nightly',
      datasetId: 'ds_live',
      status: 'completed' as const,
      startedAt: t0,
      finishedAt: '2026-02-01T10:05:00.000Z',
      passThreshold: 0.8,
      results: [
        { caseId: 'c1', scores: { groundedness: 0.9 }, passed: true },
        { caseId: 'c2', scores: { groundedness: 0.4 }, passed: false },
      ],
      summary: { meanScore: 0.65, passRate: 0.5, caseCount: 2 },
    };
    await store.saveEvalRun(run as never);

    const found = await store.getEvalRun(projectId, 'run_live1');
    expect(found?.status).toBe('completed');
    expect(found?.results).toHaveLength(2);
    expect((found?.summary as Record<string, unknown>).passRate).toBe(0.5);

    const listed = await store.listEvalRuns(projectId, 10);
    expect(listed.map((r) => r.id)).toContain('run_live1');
    expect(await store.getEvalRun(otherProject, 'run_live1')).toBeNull();
  });

  it('computes aggregate stats over the window', async () => {
    const stats = await store.stats(projectId, 24 * 365 * 10);
    expect(stats.traceCount).toBeGreaterThanOrEqual(3);
    expect(stats.spanCount).toBeGreaterThanOrEqual(6);
    expect(stats.totalTokens).toBeGreaterThan(0);
    expect(stats.totalCostUsd).toBeGreaterThan(0);
    expect(stats.p50LatencyMs).toBeGreaterThanOrEqual(0);
    expect(stats.p95LatencyMs).toBeGreaterThanOrEqual(stats.p50LatencyMs);
    expect(stats.models.some((m) => m.model === 'gpt-4o-mini')).toBe(true);
  });
});
