/**
 * Zod schemas for the wire format.
 *
 * These are the single source of truth for what the API accepts. Keeping them
 * here (rather than in the API package) lets SDKs validate before sending and
 * lets the dashboard reuse the inferred types.
 */
import { z } from 'zod';

export const spanTypeSchema = z.enum([
  'llm',
  'tool',
  'retriever',
  'agent',
  'chain',
  'embedding',
  'event',
]);

export const spanStatusSchema = z.enum(['ok', 'error', 'unset']);
export const scoreSourceSchema = z.enum(['api', 'evaluator', 'human']);
export const scoreDataTypeSchema = z.enum(['numeric', 'boolean', 'categorical']);

const isoDateTime = z.string().refine((value) => !Number.isNaN(Date.parse(value)), {
  message: 'Expected an ISO-8601 date-time string',
});

export const tokenUsageSchema = z.object({
  input: z.number().int().nonnegative().optional(),
  output: z.number().int().nonnegative().optional(),
  cacheRead: z.number().int().nonnegative().optional(),
  cacheWrite: z.number().int().nonnegative().optional(),
  total: z.number().int().nonnegative().optional(),
});

export const spanErrorSchema = z.object({
  type: z.string().optional(),
  message: z.string(),
  stack: z.string().optional(),
});

export const traceSpanSchema = z.object({
  id: z.string().min(1),
  traceId: z.string().min(1),
  parentId: z.string().nullable().optional(),
  name: z.string().min(1),
  type: spanTypeSchema,
  startTime: isoDateTime,
  endTime: isoDateTime.nullable().optional(),
  durationMs: z.number().nonnegative().nullable().optional(),
  status: spanStatusSchema.default('unset'),
  level: z.number().int().nonnegative().optional(),
  model: z.string().nullable().optional(),
  provider: z.string().nullable().optional(),
  input: z.unknown().optional(),
  output: z.unknown().optional(),
  usage: tokenUsageSchema.optional(),
  costUsd: z.number().nonnegative().nullable().optional(),
  attributes: z.record(z.string(), z.unknown()).optional(),
  error: spanErrorSchema.nullable().optional(),
});

export const traceSchema = z.object({
  id: z.string().min(1),
  projectId: z.string().min(1).max(128),
  name: z.string().min(1).max(256),
  sessionId: z.string().nullable().optional(),
  userId: z.string().nullable().optional(),
  timestamp: isoDateTime,
  tags: z.array(z.string()).max(50).default([]),
  metadata: z.record(z.string(), z.unknown()).optional(),
  input: z.unknown().optional(),
  output: z.unknown().optional(),
  release: z.string().nullable().optional(),
  environment: z.string().nullable().optional(),
  bookmarked: z.boolean().optional(),
});

export const traceWithSpansSchema = traceSchema.extend({
  spans: z.array(traceSpanSchema).max(500).default([]),
});

/** Hard cap per request so one client cannot monopolise ingest. */
export const MAX_TRACES_PER_INGEST = 200;

export const ingestPayloadSchema = z.object({
  traces: z.array(traceWithSpansSchema).min(1).max(MAX_TRACES_PER_INGEST),
});

export const scoreInputSchema = z.object({
  traceId: z.string().min(1),
  spanId: z.string().nullable().optional(),
  name: z.string().min(1).max(128),
  /**
   * Numeric scores are `0..1`. Booleans are accepted for ergonomics and stored
   * as 1/0 with `dataType: 'boolean'`.
   */
  value: z.union([z.number(), z.boolean()]),
  dataType: scoreDataTypeSchema.optional(),
  comment: z.string().max(4000).nullable().optional(),
  source: scoreSourceSchema.default('api'),
  evaluatorId: z.string().nullable().optional(),
  projectId: z.string().min(1).max(128).optional(),
});

export const MAX_SCORES_PER_INGEST = 500;

export const scoreIngestPayloadSchema = z.object({
  scores: z.array(scoreInputSchema).min(1).max(MAX_SCORES_PER_INGEST),
});

export const evalCaseScoreSchema = z.object({
  evaluatorId: z.string(),
  name: z.string(),
  value: z.number().min(0).max(1),
  passed: z.boolean(),
  reason: z.string().nullable().optional(),
});

export const evalCaseResultSchema = z.object({
  caseId: z.string(),
  input: z.unknown(),
  expected: z.unknown().optional(),
  output: z.unknown(),
  scores: z.array(evalCaseScoreSchema),
  passed: z.boolean(),
  latencyMs: z.number().nonnegative(),
  costUsd: z.number().nonnegative(),
  error: z.string().nullable().optional(),
});

export const evalRunSchema = z.object({
  id: z.string().min(1),
  projectId: z.string().min(1).max(128),
  name: z.string().min(1).max(256),
  datasetId: z.string().min(1),
  status: z.enum(['running', 'completed', 'failed']),
  startedAt: isoDateTime,
  finishedAt: isoDateTime.nullable().optional(),
  passThreshold: z.number().min(0).max(1),
  results: z.array(evalCaseResultSchema),
  summary: z.object({
    total: z.number().int().nonnegative(),
    passed: z.number().int().nonnegative(),
    failed: z.number().int().nonnegative(),
    passRate: z.number().min(0).max(1),
    avgScore: z.number().min(0).max(1),
    totalCostUsd: z.number().nonnegative(),
    p50LatencyMs: z.number().nonnegative(),
    p95LatencyMs: z.number().nonnegative(),
  }),
  metadata: z.record(z.string(), z.unknown()).optional(),
});

export type IngestPayload = z.infer<typeof ingestPayloadSchema>;
export type ScoreIngestPayload = z.infer<typeof scoreIngestPayloadSchema>;
export type ScoreInput = z.infer<typeof scoreInputSchema>;
export type EvalRunPayload = z.infer<typeof evalRunSchema>;
