import type { FastifyInstance } from 'fastify';
import { afterEach, describe, expect, it } from 'vitest';
import { buildServer } from '../src/server.js';
import { MemoryStore } from '../src/store.js';

const API_KEY = 'test-key-0123456789';
let app: FastifyInstance;

function makeApp(options: { apiKey?: string } = { apiKey: API_KEY }): FastifyInstance {
  return buildServer({
    store: new MemoryStore(),
    ...(options.apiKey !== undefined ? { apiKey: options.apiKey } : {}),
  });
}

const auth = { authorization: `Bearer ${API_KEY}` };

let counter = 0;
function traceBody(overrides: Record<string, unknown> = {}): Record<string, unknown> {
  counter += 1;
  const traceId = `trc_test${counter}`;
  return {
    traces: [
      {
        id: traceId,
        projectId: 'demo',
        name: 'chat-turn',
        timestamp: '2026-02-01T10:00:00.000Z',
        tags: ['prod'],
        input: { question: 'hello' },
        output: 'hi there',
        spans: [
          {
            id: `spn_${traceId}`,
            traceId,
            name: 'answer',
            type: 'llm',
            startTime: '2026-02-01T10:00:00.000Z',
            endTime: '2026-02-01T10:00:01.000Z',
            durationMs: 1000,
            status: 'ok',
            model: 'gpt-4o-mini',
            usage: { input: 100, output: 50, total: 150 },
          },
        ],
        ...overrides,
      },
    ],
  };
}

afterEach(async () => {
  await app?.close();
});

describe('GET /health', () => {
  it('reports service status without auth', async () => {
    app = makeApp();
    const res = await app.inject({ method: 'GET', url: '/health' });
    expect(res.statusCode).toBe(200);
    const body = res.json();
    expect(body).toMatchObject({
      status: 'ok',
      service: 'tracelab-api',
      store: 'memory',
      auth: 'required',
    });
    expect(body.version).toMatch(/^\d+\.\d+\.\d+$/);
  });
});

describe('authentication', () => {
  it('rejects ingest without a key', async () => {
    app = makeApp();
    const res = await app.inject({ method: 'POST', url: '/v1/ingest', payload: traceBody() });
    expect(res.statusCode).toBe(401);
    expect(res.json().error).toBe('unauthorized');
  });

  it('rejects a wrong key', async () => {
    app = makeApp();
    const res = await app.inject({
      method: 'POST',
      url: '/v1/ingest',
      headers: { authorization: 'Bearer nope' },
      payload: traceBody(),
    });
    expect(res.statusCode).toBe(401);
  });

  it('rejects a non-bearer scheme', async () => {
    app = makeApp();
    const res = await app.inject({
      method: 'POST',
      url: '/v1/ingest',
      headers: { authorization: `Basic ${API_KEY}` },
      payload: traceBody(),
    });
    expect(res.statusCode).toBe(401);
  });

  it('accepts the correct key', async () => {
    app = makeApp();
    const res = await app.inject({
      method: 'POST',
      url: '/v1/ingest',
      headers: auth,
      payload: traceBody(),
    });
    expect(res.statusCode).toBe(202);
    expect(res.json().accepted).toBe(1);
  });

  it('runs open in development mode with no key configured', async () => {
    app = makeApp({});
    const res = await app.inject({ method: 'POST', url: '/v1/ingest', payload: traceBody() });
    expect(res.statusCode).toBe(202);
  });
});

describe('POST /v1/ingest', () => {
  it('rejects an empty batch', async () => {
    app = makeApp();
    const res = await app.inject({
      method: 'POST',
      url: '/v1/ingest',
      headers: auth,
      payload: { traces: [] },
    });
    expect(res.statusCode).toBe(400);
    expect(res.json().error).toBe('invalid_payload');
  });

  it('reports the offending field path', async () => {
    app = makeApp();
    const res = await app.inject({
      method: 'POST',
      url: '/v1/ingest',
      headers: auth,
      payload: {
        traces: [{ id: 'x', projectId: 'p', name: 'n', timestamp: 'not-a-date', spans: [] }],
      },
    });
    expect(res.statusCode).toBe(400);
    expect(res.json().issues[0].path).toBe('traces.0.timestamp');
  });

  it('merges late-arriving spans idempotently', async () => {
    app = makeApp();
    const first = traceBody({ id: 'trc_merge' });
    await app.inject({ method: 'POST', url: '/v1/ingest', headers: auth, payload: first });

    const second = traceBody({ id: 'trc_merge' });
    (second.traces as Array<{ spans: unknown[] }>)[0]!.spans = [
      {
        id: 'spn_second',
        traceId: 'trc_merge',
        name: 'second',
        type: 'tool',
        startTime: '2026-02-01T10:00:02.000Z',
        endTime: '2026-02-01T10:00:03.000Z',
        status: 'ok',
      },
    ];
    await app.inject({ method: 'POST', url: '/v1/ingest', headers: auth, payload: second });

    const res = await app.inject({ method: 'GET', url: '/v1/traces/trc_merge?projectId=demo' });
    expect(res.json().trace.spans).toHaveLength(2);
  });
});

describe('GET /v1/traces', () => {
  it('lists traces scoped to the project', async () => {
    app = makeApp();
    await app.inject({ method: 'POST', url: '/v1/ingest', headers: auth, payload: traceBody() });
    await app.inject({
      method: 'POST',
      url: '/v1/ingest',
      headers: auth,
      payload: traceBody({ projectId: 'other', name: 'other-trace' }),
    });

    const res = await app.inject({ method: 'GET', url: '/v1/traces?projectId=demo' });
    expect(res.statusCode).toBe(200);
    const body = res.json();
    expect(body.items).toHaveLength(1);
    expect(body.items[0]).toMatchObject({ name: 'chat-turn', spanCount: 1, status: 'ok' });
    expect(body.items[0].durationMs).toBe(1000);
    expect(body.items[0].models).toEqual(['gpt-4o-mini']);
  });

  it('filters by search term and status', async () => {
    app = makeApp();
    await app.inject({
      method: 'POST',
      url: '/v1/ingest',
      headers: auth,
      payload: traceBody({ name: 'alpha' }),
    });
    const failing = traceBody({ name: 'beta' });
    (failing.traces as Array<{ spans: Array<Record<string, unknown>> }>)[0]!.spans[0]!.status =
      'error';
    await app.inject({ method: 'POST', url: '/v1/ingest', headers: auth, payload: failing });

    const search = await app.inject({
      method: 'GET',
      url: '/v1/traces?projectId=demo&search=alph',
    });
    expect(search.json().items).toHaveLength(1);

    const errors = await app.inject({
      method: 'GET',
      url: '/v1/traces?projectId=demo&status=error',
    });
    expect(errors.json().items).toHaveLength(1);
    expect(errors.json().items[0].name).toBe('beta');

    const tagged = await app.inject({ method: 'GET', url: '/v1/traces?projectId=demo&tags=prod' });
    expect(tagged.json().items).toHaveLength(2);

    const missingTag = await app.inject({
      method: 'GET',
      url: '/v1/traces?projectId=demo&tags=nope',
    });
    expect(missingTag.json().items).toHaveLength(0);
  });

  it('paginates with an opaque cursor', async () => {
    app = makeApp();
    for (let i = 0; i < 5; i += 1) {
      await app.inject({
        method: 'POST',
        url: '/v1/ingest',
        headers: auth,
        payload: traceBody({ timestamp: `2026-02-01T10:00:0${i}.000Z` }),
      });
    }
    const first = await app.inject({ method: 'GET', url: '/v1/traces?projectId=demo&limit=2' });
    const firstBody = first.json();
    expect(firstBody.items).toHaveLength(2);
    expect(firstBody.nextCursor).toBeTruthy();

    const second = await app.inject({
      method: 'GET',
      url: `/v1/traces?projectId=demo&limit=2&cursor=${firstBody.nextCursor}`,
    });
    const secondBody = second.json();
    expect(secondBody.items).toHaveLength(2);
    const overlap = secondBody.items.filter((item: { id: string }) =>
      firstBody.items.some((first: { id: string }) => first.id === item.id),
    );
    expect(overlap).toHaveLength(0);
  });
});

describe('GET /v1/traces/:id', () => {
  it('returns the trace with its scores', async () => {
    app = makeApp();
    const body = traceBody({ id: 'trc_detail' });
    await app.inject({ method: 'POST', url: '/v1/ingest', headers: auth, payload: body });
    await app.inject({
      method: 'POST',
      url: '/v1/scores',
      headers: auth,
      payload: {
        projectId: 'demo',
        scores: [{ traceId: 'trc_detail', name: 'quality', value: 0.9 }],
      },
    });

    const res = await app.inject({ method: 'GET', url: '/v1/traces/trc_detail?projectId=demo' });
    expect(res.statusCode).toBe(200);
    expect(res.json().trace.id).toBe('trc_detail');
    expect(res.json().scores).toHaveLength(1);
    expect(res.json().scores[0]).toMatchObject({ name: 'quality', value: 0.9, source: 'api' });
  });

  it('404s for an unknown trace', async () => {
    app = makeApp();
    const res = await app.inject({ method: 'GET', url: '/v1/traces/trc_missing?projectId=demo' });
    expect(res.statusCode).toBe(404);
    expect(res.json().error).toBe('not_found');
  });

  it('does not leak traces across projects', async () => {
    app = makeApp();
    await app.inject({
      method: 'POST',
      url: '/v1/ingest',
      headers: auth,
      payload: traceBody({ id: 'trc_scoped' }),
    });
    const res = await app.inject({
      method: 'GET',
      url: '/v1/traces/trc_scoped?projectId=someone-else',
    });
    expect(res.statusCode).toBe(404);
  });
});

describe('POST /v1/scores', () => {
  it('clamps and normalises boolean scores', async () => {
    app = makeApp();
    const res = await app.inject({
      method: 'POST',
      url: '/v1/scores',
      headers: auth,
      payload: {
        projectId: 'demo',
        scores: [
          { traceId: 'trc_a', name: 'too-big', value: 5 },
          { traceId: 'trc_a', name: 'bool', value: true },
          { traceId: 'trc_a', name: 'negative', value: -2 },
        ],
      },
    });
    expect(res.statusCode).toBe(202);

    const list = await app.inject({ method: 'GET', url: '/v1/traces/trc_a/scores?projectId=demo' });
    const values = list.json().items.map((s: { value: number }) => s.value);
    expect(values).toEqual([1, 1, 0]);
    expect(list.json().items[1].dataType).toBe('boolean');
  });

  it('rejects scores without a trace id', async () => {
    app = makeApp();
    const res = await app.inject({
      method: 'POST',
      url: '/v1/scores',
      headers: auth,
      payload: { scores: [{ name: 'x', value: 1 }] },
    });
    expect(res.statusCode).toBe(400);
  });
});

describe('GET /v1/stats', () => {
  it('aggregates traces, cost, tokens and scores', async () => {
    app = makeApp();
    const now = new Date().toISOString();
    const body = traceBody({ id: 'trc_stat', timestamp: now });
    (body.traces as Array<{ spans: Array<Record<string, unknown>> }>)[0]!.spans[0]!.costUsd = 0.002;
    await app.inject({ method: 'POST', url: '/v1/ingest', headers: auth, payload: body });
    await app.inject({
      method: 'POST',
      url: '/v1/scores',
      headers: auth,
      payload: {
        projectId: 'demo',
        scores: [{ traceId: 'trc_stat', name: 'quality', value: 0.8 }],
      },
    });

    const res = await app.inject({ method: 'GET', url: '/v1/stats?projectId=demo&windowHours=24' });
    expect(res.statusCode).toBe(200);
    const body2 = res.json();
    expect(body2.traceCount).toBeGreaterThanOrEqual(1);
    expect(body2.totalTokens).toBe(150);
    expect(body2.models[0]).toMatchObject({ model: 'gpt-4o-mini', count: 1 });
    expect(body2.scores[0]).toMatchObject({ name: 'quality', count: 1 });
    expect(body2.errorRate).toBe(0);
  });

  it('excludes traces outside the window', async () => {
    app = makeApp();
    await app.inject({
      method: 'POST',
      url: '/v1/ingest',
      headers: auth,
      payload: traceBody({ timestamp: '2020-01-01T00:00:00.000Z' }),
    });
    const res = await app.inject({ method: 'GET', url: '/v1/stats?projectId=demo&windowHours=24' });
    expect(res.json().traceCount).toBe(0);
  });
});

describe('eval runs', () => {
  function evalRunBody() {
    return {
      id: 'evr_test1',
      projectId: 'demo',
      name: 'capitals',
      datasetId: 'capitals-v1',
      status: 'completed',
      startedAt: '2026-02-01T10:00:00.000Z',
      finishedAt: '2026-02-01T10:01:00.000Z',
      passThreshold: 0.5,
      results: [],
      summary: {
        total: 0,
        passed: 0,
        failed: 0,
        passRate: 0,
        avgScore: 0,
        totalCostUsd: 0,
        p50LatencyMs: 0,
        p95LatencyMs: 0,
      },
    };
  }

  it('stores and retrieves an eval run', async () => {
    app = makeApp();
    const created = await app.inject({
      method: 'POST',
      url: '/v1/eval-runs',
      headers: auth,
      payload: evalRunBody(),
    });
    expect(created.statusCode).toBe(202);
    expect(created.json().id).toBe('evr_test1');

    const res = await app.inject({ method: 'GET', url: '/v1/eval-runs/evr_test1?projectId=demo' });
    expect(res.statusCode).toBe(200);
    expect(res.json().name).toBe('capitals');
  });

  it('lists runs newest first', async () => {
    app = makeApp();
    await app.inject({
      method: 'POST',
      url: '/v1/eval-runs',
      headers: auth,
      payload: evalRunBody(),
    });
    await app.inject({
      method: 'POST',
      url: '/v1/eval-runs',
      headers: auth,
      payload: { ...evalRunBody(), id: 'evr_test2', startedAt: '2026-03-01T10:00:00.000Z' },
    });
    const res = await app.inject({ method: 'GET', url: '/v1/eval-runs?projectId=demo' });
    expect(res.json().items[0].id).toBe('evr_test2');
  });

  it('validates the run payload', async () => {
    app = makeApp();
    const res = await app.inject({
      method: 'POST',
      url: '/v1/eval-runs',
      headers: auth,
      payload: { ...evalRunBody(), passThreshold: 42 },
    });
    expect(res.statusCode).toBe(400);
  });

  it('404s for an unknown run', async () => {
    app = makeApp();
    const res = await app.inject({
      method: 'GET',
      url: '/v1/eval-runs/evr_missing?projectId=demo',
    });
    expect(res.statusCode).toBe(404);
  });
});

describe('HTTP hygiene', () => {
  it('sets CORS headers', async () => {
    app = makeApp();
    const res = await app.inject({ method: 'GET', url: '/health' });
    expect(res.headers['access-control-allow-origin']).toBe('*');
  });

  it('answers preflight requests', async () => {
    app = makeApp();
    const res = await app.inject({ method: 'OPTIONS', url: '/v1/ingest' });
    expect(res.statusCode).toBe(204);
  });

  it('returns a JSON 404 for unknown routes', async () => {
    app = makeApp();
    const res = await app.inject({ method: 'GET', url: '/nope' });
    expect(res.statusCode).toBe(404);
    expect(res.json().error).toBe('not_found');
  });
});
