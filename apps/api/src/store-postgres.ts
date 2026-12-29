import type { EvalRun, Score, TraceSpan, TraceWithSpans } from '@tracelab/core';
/**
 * PostgreSQL store.
 *
 * Requires `db/migrations/0001_init.sql`. Every method mirrors `Store`; the
 * in-memory implementation is the reference for behaviour.
 */
import { Pool } from 'pg';
import { nowMs } from './clock.js';
import type { Page, ProjectStats, Store, TraceListItem, TraceQuery } from './store.js';

export interface PostgresStoreOptions {
  connectionString: string;
  /** Max pool size. Default 5 (serverless-friendly). */
  max?: number;
  /** Overrides TLS entirely. Leave unset to honour `sslmode` in the URL. */
  ssl?: boolean;
}

/**
 * TLS decision.
 *
 * Managed providers (Supabase, RDS, Neon) require TLS and present a CA the node
 * runtime does not trust by default, so `rejectUnauthorized: false` is the
 * working default. A self-hosted PostgreSQL usually has no TLS at all, and an
 * unconditional `ssl` option makes those deployments fail with "The server does
 * not support SSL connections" — so `sslmode=disable` in the URL must win, the
 * same way libpq and `pg-connection-string` treat it.
 */
export function resolveSsl(
  connectionString: string,
  explicit: boolean | undefined,
): false | { rejectUnauthorized: boolean } | undefined {
  if (explicit === false) return undefined;
  let sslmode: string | null = null;
  try {
    sslmode = new URL(connectionString).searchParams.get('sslmode');
  } catch {
    // Not a URL we can parse (e.g. key/value form): keep the managed default.
  }
  if (sslmode === 'disable' || sslmode === 'allow' || sslmode === 'prefer') return undefined;
  if (sslmode === 'require' || sslmode === 'no-verify') return { rejectUnauthorized: false };
  if (sslmode === 'verify-ca' || sslmode === 'verify-full') return { rejectUnauthorized: true };
  return { rejectUnauthorized: false };
}

interface TraceRow {
  id: string;
  project_id: string;
  name: string;
  timestamp: Date;
  session_id: string | null;
  user_id: string | null;
  tags: string[] | null;
  metadata: Record<string, unknown> | null;
  input: unknown;
  output: unknown;
  release: string | null;
  environment: string | null;
  bookmarked: boolean;
}

interface SpanRow {
  id: string;
  trace_id: string;
  parent_id: string | null;
  name: string;
  type: string;
  start_time: Date;
  end_time: Date | null;
  duration_ms: number | null;
  status: string;
  level: number;
  model: string | null;
  provider: string | null;
  input: unknown;
  output: unknown;
  usage: unknown;
  cost_usd: number | null;
  attributes: Record<string, unknown> | null;
  error: unknown;
}

export class PostgresStore implements Store {
  readonly kind = 'postgres';
  private readonly pool: Pool;

  constructor(options: PostgresStoreOptions) {
    this.pool = new Pool({
      connectionString: options.connectionString,
      max: options.max ?? 5,
      ssl: resolveSsl(options.connectionString, options.ssl),
    });
  }

  async init(): Promise<void> {
    await this.pool.query('SELECT 1');
  }

  async close(): Promise<void> {
    await this.pool.end();
  }

  /**
   * Escape hatch for schema checks, maintenance jobs and test cleanup.
   *
   * Deliberately not part of the `Store` contract: it is PostgreSQL-specific
   * and has no meaningful in-memory equivalent. Always pass values through
   * `params` — never interpolate them into `sql`.
   */
  async raw<T extends Record<string, unknown> = Record<string, unknown>>(
    sql: string,
    params: unknown[] = [],
  ): Promise<T[]> {
    const result = await this.pool.query(sql, params);
    return result.rows as T[];
  }

  async upsertTrace(trace: TraceWithSpans): Promise<void> {
    const client = await this.pool.connect();
    try {
      await client.query('BEGIN');
      await client.query(
        `INSERT INTO traces
           (id, project_id, name, timestamp, session_id, user_id, tags, metadata, input, output, release, environment, bookmarked)
         VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13)
         ON CONFLICT (id) DO UPDATE SET
           name = EXCLUDED.name,
           tags = EXCLUDED.tags,
           metadata = COALESCE(EXCLUDED.metadata, traces.metadata),
           input = COALESCE(EXCLUDED.input, traces.input),
           output = COALESCE(EXCLUDED.output, traces.output),
           session_id = COALESCE(EXCLUDED.session_id, traces.session_id),
           user_id = COALESCE(EXCLUDED.user_id, traces.user_id)`,
        [
          trace.id,
          trace.projectId,
          trace.name,
          trace.timestamp,
          trace.sessionId ?? null,
          trace.userId ?? null,
          trace.tags ?? [],
          trace.metadata ? JSON.stringify(trace.metadata) : null,
          trace.input === undefined ? null : JSON.stringify(trace.input),
          trace.output === undefined ? null : JSON.stringify(trace.output),
          trace.release ?? null,
          trace.environment ?? null,
          trace.bookmarked ?? false,
        ],
      );

      for (const span of trace.spans) {
        await client.query(
          `INSERT INTO spans
             (id, trace_id, parent_id, name, type, start_time, end_time, duration_ms, status, level,
              model, provider, input, output, usage, cost_usd, attributes, error)
           VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14,$15,$16,$17,$18)
           ON CONFLICT (id) DO UPDATE SET
             end_time = EXCLUDED.end_time,
             duration_ms = EXCLUDED.duration_ms,
             status = EXCLUDED.status,
             output = EXCLUDED.output,
             usage = EXCLUDED.usage,
             cost_usd = EXCLUDED.cost_usd,
             error = EXCLUDED.error`,
          [
            span.id,
            trace.id,
            span.parentId ?? null,
            span.name,
            span.type,
            span.startTime,
            span.endTime ?? null,
            span.durationMs ?? null,
            span.status,
            span.level ?? 0,
            span.model ?? null,
            span.provider ?? null,
            span.input === undefined ? null : JSON.stringify(span.input),
            span.output === undefined ? null : JSON.stringify(span.output),
            span.usage ? JSON.stringify(span.usage) : null,
            span.costUsd ?? null,
            span.attributes ? JSON.stringify(span.attributes) : null,
            span.error ? JSON.stringify(span.error) : null,
          ],
        );
      }
      await client.query('COMMIT');
    } catch (error) {
      await client.query('ROLLBACK');
      throw error;
    } finally {
      client.release();
    }
  }

  private mapSpan(row: SpanRow): TraceSpan {
    return {
      id: row.id,
      traceId: row.trace_id,
      parentId: row.parent_id,
      name: row.name,
      type: row.type as TraceSpan['type'],
      startTime: row.start_time.toISOString(),
      endTime: row.end_time ? row.end_time.toISOString() : null,
      durationMs: row.duration_ms,
      status: row.status as TraceSpan['status'],
      level: row.level,
      model: row.model,
      provider: row.provider,
      input: row.input ?? undefined,
      output: row.output ?? undefined,
      usage: (row.usage as TraceSpan['usage']) ?? undefined,
      costUsd: row.cost_usd,
      attributes: row.attributes ?? undefined,
      error: (row.error as TraceSpan['error']) ?? null,
    };
  }

  async getTrace(projectId: string, id: string): Promise<TraceWithSpans | null> {
    const traceResult = await this.pool.query<TraceRow>(
      'SELECT * FROM traces WHERE id = $1 AND project_id = $2',
      [id, projectId],
    );
    const row = traceResult.rows[0];
    if (!row) return null;
    const spanResult = await this.pool.query<SpanRow>(
      'SELECT * FROM spans WHERE trace_id = $1 ORDER BY start_time ASC',
      [id],
    );
    return {
      id: row.id,
      projectId: row.project_id,
      name: row.name,
      timestamp: row.timestamp.toISOString(),
      sessionId: row.session_id,
      userId: row.user_id,
      tags: row.tags ?? [],
      metadata: row.metadata ?? undefined,
      input: row.input ?? undefined,
      output: row.output ?? undefined,
      release: row.release,
      environment: row.environment,
      bookmarked: row.bookmarked,
      spans: spanResult.rows.map((span) => this.mapSpan(span)),
    };
  }

  async listTraces(query: TraceQuery): Promise<Page<TraceListItem>> {
    const limit = Math.min(Math.max(query.limit ?? 50, 1), 200);
    const params: unknown[] = [query.projectId];
    const clauses: string[] = ['t.project_id = $1'];

    if (query.search) {
      params.push(`%${query.search}%`);
      clauses.push(`(t.name ILIKE $${params.length} OR t.id = $${params.length + 1})`);
      params.push(query.search);
    }
    if (query.status === 'error') {
      clauses.push(`EXISTS (SELECT 1 FROM spans s WHERE s.trace_id = t.id AND s.status = 'error')`);
    }
    if (query.status === 'ok') {
      clauses.push(
        `NOT EXISTS (SELECT 1 FROM spans s WHERE s.trace_id = t.id AND s.status = 'error')`,
      );
    }
    if (query.tags && query.tags.length > 0) {
      params.push(query.tags);
      clauses.push(`t.tags @> $${params.length}`);
    }
    if (query.from) {
      params.push(query.from);
      clauses.push(`t.timestamp >= $${params.length}`);
    }
    if (query.to) {
      params.push(query.to);
      clauses.push(`t.timestamp <= $${params.length}`);
    }
    if (query.cursor) {
      const [timestamp, id] = Buffer.from(query.cursor, 'base64url').toString('utf8').split('|');
      if (timestamp && id) {
        params.push(timestamp, id);
        clauses.push(
          `(t.timestamp, t.id) < ($${params.length - 1}::timestamptz, $${params.length})`,
        );
      }
    }

    params.push(limit + 1);
    const sql = `
      SELECT
        t.id, t.project_id, t.name, t.timestamp, t.session_id, t.user_id, t.tags,
        COALESCE(COUNT(s.id), 0)::int                         AS span_count,
        COALESCE(SUM(s.cost_usd), 0)::float8                  AS total_cost,
        COALESCE(SUM((s.usage->>'total')::int), 0)::int       AS total_tokens,
        COALESCE(MAX(s.end_time), MAX(s.start_time), t.timestamp) AS last_end,
        BOOL_OR(s.status = 'error')                           AS has_error,
        ARRAY_REMOVE(ARRAY_AGG(DISTINCT s.model), NULL)       AS models
      FROM traces t
      LEFT JOIN spans s ON s.trace_id = t.id
      WHERE ${clauses.join(' AND ')}
      GROUP BY t.id
      ORDER BY t.timestamp DESC, t.id DESC
      LIMIT $${params.length}`;

    const result = await this.pool.query(sql, params);
    const hasMore = result.rows.length > limit;
    const rows = hasMore ? result.rows.slice(0, limit) : result.rows;

    const items: TraceListItem[] = rows.map((row) => {
      const timestamp = (row.timestamp as Date).toISOString();
      return {
        id: row.id as string,
        projectId: row.project_id as string,
        name: row.name as string,
        timestamp,
        sessionId: (row.session_id as string | null) ?? null,
        userId: (row.user_id as string | null) ?? null,
        tags: (row.tags as string[] | null) ?? [],
        spanCount: Number(row.span_count ?? 0),
        durationMs: Math.max(
          0,
          new Date(row.last_end as Date).getTime() - new Date(row.timestamp as Date).getTime(),
        ),
        totalCostUsd: Number(row.total_cost ?? 0),
        totalTokens: Number(row.total_tokens ?? 0),
        status: row.has_error ? 'error' : 'ok',
        models: ((row.models as (string | null)[] | null) ?? []).filter(
          (model): model is string => typeof model === 'string',
        ),
      };
    });

    const last = items.at(-1);
    return {
      items,
      nextCursor:
        hasMore && last ? Buffer.from(`${last.timestamp}|${last.id}`).toString('base64url') : null,
    };
  }

  async addScores(scores: Score[]): Promise<void> {
    if (scores.length === 0) return;
    const client = await this.pool.connect();
    try {
      await client.query('BEGIN');
      for (const score of scores) {
        await client.query(
          `INSERT INTO scores
             (id, project_id, trace_id, span_id, name, value, data_type, comment, source, evaluator_id, created_at)
           VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11)
           ON CONFLICT (id) DO NOTHING`,
          [
            score.id,
            score.projectId,
            score.traceId,
            score.spanId ?? null,
            score.name,
            score.value,
            score.dataType,
            score.comment ?? null,
            score.source,
            score.evaluatorId ?? null,
            score.createdAt ?? new Date().toISOString(),
          ],
        );
      }
      await client.query('COMMIT');
    } catch (error) {
      await client.query('ROLLBACK');
      throw error;
    } finally {
      client.release();
    }
  }

  async listScores(projectId: string, traceId: string): Promise<Score[]> {
    const result = await this.pool.query(
      'SELECT * FROM scores WHERE project_id = $1 AND trace_id = $2 ORDER BY created_at ASC',
      [projectId, traceId],
    );
    return result.rows.map((row) => ({
      id: row.id as string,
      projectId: row.project_id as string,
      traceId: row.trace_id as string,
      spanId: (row.span_id as string | null) ?? null,
      name: row.name as string,
      value: Number(row.value),
      dataType: row.data_type as Score['dataType'],
      comment: (row.comment as string | null) ?? null,
      source: row.source as Score['source'],
      evaluatorId: (row.evaluator_id as string | null) ?? null,
      createdAt: (row.created_at as Date).toISOString(),
    }));
  }

  async saveEvalRun(run: EvalRun): Promise<void> {
    await this.pool.query(
      `INSERT INTO eval_runs
         (id, project_id, name, dataset_id, status, started_at, finished_at, pass_threshold, results, summary, metadata)
       VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11)
       ON CONFLICT (id) DO UPDATE SET
         status = EXCLUDED.status,
         finished_at = EXCLUDED.finished_at,
         results = EXCLUDED.results,
         summary = EXCLUDED.summary`,
      [
        run.id,
        run.projectId,
        run.name,
        run.datasetId,
        run.status,
        run.startedAt,
        run.finishedAt ?? null,
        run.passThreshold,
        JSON.stringify(run.results),
        JSON.stringify(run.summary),
        run.metadata ? JSON.stringify(run.metadata) : null,
      ],
    );
  }

  private mapEvalRun(row: Record<string, unknown>): EvalRun {
    return {
      id: row.id as string,
      projectId: row.project_id as string,
      name: row.name as string,
      datasetId: row.dataset_id as string,
      status: row.status as EvalRun['status'],
      startedAt: (row.started_at as Date).toISOString(),
      finishedAt: row.finished_at ? (row.finished_at as Date).toISOString() : null,
      passThreshold: Number(row.pass_threshold),
      results: (row.results as EvalRun['results']) ?? [],
      summary: row.summary as EvalRun['summary'],
      metadata: (row.metadata as Record<string, unknown> | null) ?? undefined,
    };
  }

  async getEvalRun(projectId: string, id: string): Promise<EvalRun | null> {
    const result = await this.pool.query(
      'SELECT * FROM eval_runs WHERE id = $1 AND project_id = $2',
      [id, projectId],
    );
    const row = result.rows[0];
    return row ? this.mapEvalRun(row) : null;
  }

  async listEvalRuns(projectId: string, limit = 20): Promise<EvalRun[]> {
    const result = await this.pool.query(
      'SELECT * FROM eval_runs WHERE project_id = $1 ORDER BY started_at DESC LIMIT $2',
      [projectId, Math.min(Math.max(limit, 1), 100)],
    );
    return result.rows.map((row) => this.mapEvalRun(row));
  }

  async stats(projectId: string, windowHours = 24): Promise<ProjectStats> {
    const since = new Date(nowMs() - windowHours * 3_600_000).toISOString();
    const aggregate = await this.pool.query(
      `WITH windowed AS (
         SELECT t.id, s.id AS span_id, t.timestamp, s.cost_usd, s.usage, s.model, s.status,
                EXTRACT(EPOCH FROM (COALESCE(MAX(s.end_time) OVER (PARTITION BY t.id),
                                             s.start_time) - MIN(s.start_time) OVER (PARTITION BY t.id))) * 1000 AS latency_ms
         FROM traces t LEFT JOIN spans s ON s.trace_id = t.id
         WHERE t.project_id = $1 AND t.timestamp >= $2
       )
       SELECT
         COUNT(DISTINCT id)::int                                   AS trace_count,
         COUNT(span_id)::int                                        AS span_count,
         COUNT(DISTINCT id) FILTER (WHERE status = 'error')::int    AS error_trace_count,
         COALESCE(SUM(cost_usd), 0)::float8                         AS total_cost,
         COALESCE(SUM((usage->>'total')::int), 0)::int              AS total_tokens,
         COALESCE(PERCENTILE_CONT(0.5) WITHIN GROUP (ORDER BY latency_ms), 0)::float8  AS p50,
         COALESCE(PERCENTILE_CONT(0.95) WITHIN GROUP (ORDER BY latency_ms), 0)::float8 AS p95
       FROM windowed`,
      [projectId, since],
    );

    const models = await this.pool.query(
      `SELECT s.model, COUNT(*)::int AS count, COALESCE(SUM(s.cost_usd), 0)::float8 AS cost
       FROM spans s JOIN traces t ON t.id = s.trace_id
       WHERE t.project_id = $1 AND t.timestamp >= $2 AND s.model IS NOT NULL
       GROUP BY s.model ORDER BY count DESC LIMIT 20`,
      [projectId, since],
    );

    const scores = await this.pool.query(
      `SELECT name, COUNT(*)::int AS count, AVG(value)::float8 AS avg
       FROM scores WHERE project_id = $1 AND created_at >= $2
       GROUP BY name ORDER BY count DESC LIMIT 50`,
      [projectId, since],
    );

    const row = aggregate.rows[0] ?? {};
    const traceCount = Number(row.trace_count ?? 0);
    const errorTraceCount = Number(row.error_trace_count ?? 0);

    return {
      projectId,
      windowHours,
      traceCount,
      spanCount: Number(row.span_count ?? 0),
      errorTraceCount,
      errorRate: traceCount === 0 ? 0 : errorTraceCount / traceCount,
      totalCostUsd: Number(row.total_cost ?? 0),
      totalTokens: Number(row.total_tokens ?? 0),
      p50LatencyMs: Number(row.p50 ?? 0),
      p95LatencyMs: Number(row.p95 ?? 0),
      models: models.rows.map((m) => ({
        model: m.model as string,
        count: Number(m.count),
        costUsd: Number(m.cost),
      })),
      scores: scores.rows.map((s) => ({
        name: s.name as string,
        count: Number(s.count),
        avg: Number(s.avg),
      })),
    };
  }
}
