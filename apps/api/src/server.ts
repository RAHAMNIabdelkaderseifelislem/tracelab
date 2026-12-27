import {
  type EvalRun,
  type Score,
  type ScoreDataType,
  VERSION,
  evalRunSchema,
  ids,
  ingestPayloadSchema,
  nowIso,
  scoreIngestPayloadSchema,
} from '@tracelab/core';
import Fastify, {
  type FastifyError,
  type FastifyInstance,
  type FastifyReply,
  type FastifyRequest,
} from 'fastify';
/**
 * TraceLab API server.
 *
 * The server is built by a factory so tests can inject an in-memory store and
 * a fixed API key, and so the same instance can run under a Node process, a
 * serverless function, or `fastify.inject()`.
 */
import { ZodError } from 'zod';
import { bearerToken, safeCompare } from './auth.js';
import { MemoryStore, type Store } from './store.js';

export interface ServerOptions {
  store?: Store;
  /** Required on write endpoints when set. */
  apiKey?: string;
  logger?: boolean;
  /** Allowed dashboard origin, or `*` for any. */
  corsOrigin?: string;
}

const DEFAULT_PROJECT = 'default';

function projectFrom(request: FastifyRequest): string {
  const query = request.query as Record<string, unknown>;
  const body = request.body as Record<string, unknown> | undefined;
  const value = query.projectId ?? body?.projectId;
  return typeof value === 'string' && value.length > 0 ? value : DEFAULT_PROJECT;
}

function limitFrom(request: FastifyRequest, fallback = 50): number {
  const query = request.query as Record<string, unknown>;
  const raw = Number.parseInt(String(query.limit ?? ''), 10);
  return Number.isFinite(raw) && raw > 0 ? raw : fallback;
}

function badRequest(reply: FastifyReply, error: ZodError): FastifyReply {
  return reply.status(400).send({
    error: 'invalid_payload',
    issues: error.issues.map((issue) => ({
      path: issue.path.join('.') || '(root)',
      message: issue.message,
    })),
  });
}

export function buildServer(options: ServerOptions = {}): FastifyInstance {
  const store = options.store ?? new MemoryStore();
  const apiKey = options.apiKey;
  const corsOrigin = options.corsOrigin ?? '*';
  const app = Fastify({ logger: options.logger ?? false, bodyLimit: 8 * 1024 * 1024 });
  const startedAt = Date.now();

  // --- CORS ---------------------------------------------------------------
  app.addHook('onRequest', async (request, reply) => {
    reply.header('access-control-allow-origin', corsOrigin);
    reply.header('access-control-allow-headers', 'content-type, authorization');
    reply.header('access-control-allow-methods', 'GET, POST, OPTIONS');
    if (request.method === 'OPTIONS') return reply.status(204).send();
    return undefined;
  });

  app.addHook('onReady', async () => {
    await store.init();
  });

  app.addHook('onClose', async () => {
    await store.close();
  });

  // --- Auth ---------------------------------------------------------------
  const requireAuth = async (request: FastifyRequest, reply: FastifyReply): Promise<void> => {
    if (!apiKey) return; // development mode
    const token = bearerToken(request.headers.authorization);
    if (!token || !safeCompare(token, apiKey)) {
      reply.status(401).send({ error: 'unauthorized', message: 'Invalid or missing API key' });
      return reply;
    }
    return;
  };

  // --- Health -------------------------------------------------------------
  app.get('/health', async () => ({
    status: 'ok',
    service: 'tracelab-api',
    version: VERSION,
    store: store.kind,
    auth: apiKey ? 'required' : 'open',
    uptimeSeconds: Math.round((Date.now() - startedAt) / 1000),
  }));

  // --- Ingest -------------------------------------------------------------
  app.post('/v1/ingest', { preHandler: requireAuth }, async (request, reply) => {
    const parsed = ingestPayloadSchema.safeParse(request.body);
    if (!parsed.success) return badRequest(reply, parsed.error);

    for (const trace of parsed.data.traces) {
      await store.upsertTrace(trace);
    }
    return reply.status(202).send({ accepted: parsed.data.traces.length });
  });

  app.post('/v1/scores', { preHandler: requireAuth }, async (request, reply) => {
    const parsed = scoreIngestPayloadSchema.safeParse(request.body);
    if (!parsed.success) return badRequest(reply, parsed.error);

    const fallbackProject = projectFrom(request);
    const createdAt = nowIso();
    const scores: Score[] = parsed.data.scores.map((input) => {
      const dataType: ScoreDataType =
        input.dataType ?? (typeof input.value === 'boolean' ? 'boolean' : 'numeric');
      const numeric = typeof input.value === 'boolean' ? (input.value ? 1 : 0) : input.value;
      return {
        id: ids.score(),
        projectId: input.projectId ?? fallbackProject,
        traceId: input.traceId,
        spanId: input.spanId ?? null,
        name: input.name,
        value: Math.min(1, Math.max(0, numeric)),
        dataType,
        comment: input.comment ?? null,
        source: input.source,
        evaluatorId: input.evaluatorId ?? null,
        createdAt,
      };
    });

    await store.addScores(scores);
    return reply.status(202).send({ accepted: scores.length });
  });

  // --- Query --------------------------------------------------------------
  app.get('/v1/traces', async (request) => {
    const query = request.query as Record<string, unknown>;
    const page = await store.listTraces({
      projectId: projectFrom(request),
      search: typeof query.search === 'string' ? query.search : undefined,
      status: query.status === 'ok' || query.status === 'error' ? query.status : undefined,
      tags:
        typeof query.tags === 'string'
          ? query.tags
              .split(',')
              .map((tag) => tag.trim())
              .filter(Boolean)
          : undefined,
      from: typeof query.from === 'string' ? query.from : undefined,
      to: typeof query.to === 'string' ? query.to : undefined,
      limit: limitFrom(request),
      cursor: typeof query.cursor === 'string' ? query.cursor : null,
    });
    return page;
  });

  app.get('/v1/traces/:id', async (request, reply) => {
    const { id } = request.params as { id: string };
    const projectId = projectFrom(request);
    const trace = await store.getTrace(projectId, id);
    if (!trace) return reply.status(404).send({ error: 'not_found', message: `No trace ${id}` });
    const scores = await store.listScores(projectId, id);
    return { trace, scores };
  });

  app.get('/v1/traces/:id/scores', async (request) => {
    const { id } = request.params as { id: string };
    return { items: await store.listScores(projectFrom(request), id) };
  });

  app.get('/v1/stats', async (request) => {
    const query = request.query as Record<string, unknown>;
    const windowHours = Number.parseInt(String(query.windowHours ?? '24'), 10);
    return store.stats(projectFrom(request), Number.isFinite(windowHours) ? windowHours : 24);
  });

  // --- Eval runs ----------------------------------------------------------
  app.post('/v1/eval-runs', { preHandler: requireAuth }, async (request, reply) => {
    const parsed = evalRunSchema.safeParse(request.body);
    if (!parsed.success) return badRequest(reply, parsed.error);

    // Map explicitly: schema inference treats `unknown` fields as optional,
    // while the stored domain type requires them.
    const run: EvalRun = {
      ...parsed.data,
      projectId: parsed.data.projectId ?? projectFrom(request),
      results: parsed.data.results.map((result) => ({
        ...result,
        input: result.input ?? null,
        output: result.output ?? null,
        expected: result.expected,
        error: result.error ?? null,
      })),
    };
    await store.saveEvalRun(run);
    return reply.status(202).send({ id: run.id });
  });

  app.get('/v1/eval-runs', async (request) => {
    const runs = await store.listEvalRuns(projectFrom(request), limitFrom(request, 20));
    return {
      items: runs.map((run) => ({
        id: run.id,
        name: run.name,
        status: run.status,
        startedAt: run.startedAt,
        finishedAt: run.finishedAt ?? null,
        summary: run.summary,
      })),
    };
  });

  app.get('/v1/eval-runs/:id', async (request, reply) => {
    const { id } = request.params as { id: string };
    const run = await store.getEvalRun(projectFrom(request), id);
    if (!run) return reply.status(404).send({ error: 'not_found', message: `No eval run ${id}` });
    return run;
  });

  app.setErrorHandler((error: FastifyError, _request, reply) => {
    if (error instanceof ZodError) return badRequest(reply, error);
    const status = error.statusCode && error.statusCode >= 400 ? error.statusCode : 500;
    return reply.status(status).send({
      error: status === 500 ? 'internal_error' : 'request_error',
      message: status === 500 ? 'Unexpected server error' : error.message,
    });
  });

  app.setNotFoundHandler((request, reply) =>
    reply
      .status(404)
      .send({ error: 'not_found', message: `No route for ${request.method} ${request.url}` }),
  );

  return app;
}
