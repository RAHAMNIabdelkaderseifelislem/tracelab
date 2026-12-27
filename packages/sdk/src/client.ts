import { AsyncLocalStorage } from 'node:async_hooks';
/**
 * The TraceLab client.
 *
 * ```ts
 * const tracelab = new TraceLab({ projectId: 'prod', apiKey: process.env.TRACELAB_API_KEY });
 *
 * const answer = await tracelab.trace('chat-turn', async (trace) => {
 *   trace.setInput({ question });
 *   const gen = trace.generation('answer', { model: 'gpt-4o', input: prompt });
 *   const completion = await callModel(prompt);
 *   gen.end({ output: completion.text, usage: completion.usage });
 *   return completion.text;
 * });
 * ```
 */
import {
  type RedactionOptions,
  type Score,
  type ScoreDataType,
  type SpanError,
  type SpanStatus,
  type SpanType,
  type TokenUsage,
  type TraceSpan,
  type TraceWithSpans,
  computeCostUsd,
  durationMsBetween,
  ids,
  nowIso,
  normalizeUsage,
  redact,
  startTimer,
} from '@tracelab/core';
import { ConsoleExporter, type ExportBatch, type Exporter, HttpExporter } from './exporters.js';

export interface TraceLabOptions {
  /** Tenant bucket written on every trace. Default `default`. */
  projectId?: string;
  /** Shared secret for the ingestion API. */
  apiKey?: string;
  /** API root. Default `http://localhost:8787`. */
  baseUrl?: string;
  /** Deployment environment recorded on traces, e.g. `prod`. */
  environment?: string;
  /** Application version recorded on traces, e.g. a git SHA. */
  release?: string;
  /** Suppress all work and exports. Useful in unit tests. */
  disabled?: boolean;
  /** Default redaction behaviour for payloads. */
  redaction?: RedactionOptions;
  /** Auto-flush interval in ms. `0` disables the timer. Default 2_000. */
  flushIntervalMs?: number;
  /** Traces per export batch. Default 50. */
  maxBatchSize?: number;
  /** Queue cap; oldest items are dropped past this. Default 1_000. */
  maxQueueSize?: number;
  /** Custom transport. Defaults to HTTP when `apiKey` is set, else console. */
  exporter?: Exporter;
  /** Called when an export fails; the host app is never crashed. */
  onError?: (error: unknown) => void;
  /** Log SDK lifecycle events. Default false. */
  debug?: boolean;
}

export interface TraceOptions {
  sessionId?: string;
  userId?: string;
  tags?: string[];
  metadata?: Record<string, unknown>;
  input?: unknown;
  environment?: string;
  release?: string;
}

export interface SpanOptions {
  input?: unknown;
  attributes?: Record<string, unknown>;
  model?: string;
  provider?: string;
}

export interface GenerationEndOptions {
  output?: unknown;
  usage?: TokenUsage;
  model?: string;
  provider?: string;
  /** Override computed cost. */
  costUsd?: number | null;
  attributes?: Record<string, unknown>;
}

interface SpanDraft {
  id: string;
  traceId: string;
  parentId: string | null;
  name: string;
  type: SpanType;
  startTime: string;
  endTime: string | null;
  durationMs: number | null;
  status: SpanStatus;
  level: number;
  model?: string | null;
  provider?: string | null;
  input?: unknown;
  output?: unknown;
  usage?: TokenUsage;
  costUsd?: number | null;
  attributes?: Record<string, unknown>;
  error?: SpanError | null;
}

interface TraceDraft {
  id: string;
  projectId: string;
  name: string;
  sessionId: string | null;
  userId: string | null;
  timestamp: string;
  tags: string[];
  metadata?: Record<string, unknown>;
  input?: unknown;
  output?: unknown;
  environment: string | null;
  release: string | null;
  spans: SpanDraft[];
  openSpans: Set<string>;
  errored: boolean;
}

interface Context {
  trace: TraceDraft;
  /** Open span ids, root-most first. The last entry is the current parent. */
  stack: string[];
}

/** Handle passed to the `trace()` callback. */
export class TraceHandle {
  constructor(
    private readonly draft: TraceDraft,
    private readonly client: TraceLabClient,
  ) {}

  get id(): string {
    return this.draft.id;
  }

  setInput(input: unknown): this {
    this.draft.input = input;
    return this;
  }

  setOutput(output: unknown): this {
    this.draft.output = output;
    return this;
  }

  setMetadata(metadata: Record<string, unknown>): this {
    this.draft.metadata = { ...this.draft.metadata, ...metadata };
    return this;
  }

  tag(...tags: string[]): this {
    for (const tag of tags) if (!this.draft.tags.includes(tag)) this.draft.tags.push(tag);
    return this;
  }

  /** Run a child span. The span is closed automatically. */
  async span<T>(
    name: string,
    fn: (span: SpanHandle) => Promise<T> | T,
    options: SpanOptions = {},
  ): Promise<T> {
    return this.client.span(name, fn, { ...options, type: 'tool' });
  }

  /** Start a model call. Call `.end()` when the response arrives. */
  generation(name: string, options: SpanOptions = {}): SpanHandle {
    return this.client.startSpan(name, 'llm', options);
  }

  /** Attach a score to this trace. */
  score(
    name: string,
    value: number | boolean,
    options: { comment?: string; dataType?: ScoreDataType } = {},
  ): void {
    this.client.score({ traceId: this.draft.id, name, value, ...options });
  }

  /** Attach a score to a specific span. */
  scoreSpan(spanId: string, name: string, value: number | boolean): void {
    this.client.score({ traceId: this.draft.id, spanId, name, value });
  }
}

/** Handle to an open span. */
export class SpanHandle {
  end(options: GenerationEndOptions = {}): void {
    this.close(options, 'ok');
  }

  error(error: unknown, options: GenerationEndOptions = {}): void {
    this.close(options, 'error', error);
  }

  constructor(
    private readonly draft: SpanDraft,
    private readonly client: TraceLabClient,
    private readonly timer: () => number,
    /** Ambient stack this span was pushed onto, popped on close. */
    private readonly ownerStack?: string[],
  ) {}

  get id(): string {
    return this.draft.id;
  }

  setAttribute(key: string, value: unknown): this {
    this.draft.attributes = { ...this.draft.attributes, [key]: value };
    return this;
  }

  score(name: string, value: number | boolean): void {
    this.client.score({ traceId: this.draft.traceId, spanId: this.draft.id, name, value });
  }

  private close(options: GenerationEndOptions, status: SpanStatus, error?: unknown): void {
    if (this.draft.endTime) return; // idempotent
    this.draft.endTime = nowIso();
    this.draft.durationMs = this.timer();
    this.draft.status = status;
    if (options.output !== undefined) this.draft.output = options.output;
    if (options.usage) this.draft.usage = normalizeUsage(options.usage);
    if (options.model) this.draft.model = options.model;
    if (options.provider) this.draft.provider = options.provider;
    if (options.attributes) {
      this.draft.attributes = { ...this.draft.attributes, ...options.attributes };
    }
    if (error !== undefined) {
      const message = error instanceof Error ? error.message : String(error);
      this.draft.error = {
        ...(error instanceof Error ? { type: error.name } : {}),
        message,
        ...(error instanceof Error && error.stack
          ? { stack: error.stack.split('\n').slice(0, 8).join('\n') }
          : {}),
      };
    }
    this.draft.costUsd =
      options.costUsd !== undefined
        ? options.costUsd
        : (computeCostUsd(this.draft.model, this.draft.usage) ?? null);
    this.client.closeSpan(this.draft, this.ownerStack);
  }
}

export class TraceLabClient {
  readonly projectId: string;
  readonly environment: string | undefined;
  readonly release: string | undefined;
  private readonly options: TraceLabOptions;
  private readonly exporter: Exporter;
  private readonly als = new AsyncLocalStorage<Context>();
  private readonly traceQueue: TraceWithSpans[] = [];
  private readonly scoreQueue: Score[] = [];
  private timer: ReturnType<typeof setInterval> | null = null;
  private flushing: Promise<void> | null = null;
  private closed = false;

  constructor(options: TraceLabOptions = {}) {
    this.options = options;
    this.projectId = options.projectId ?? 'default';
    this.environment = options.environment;
    this.release = options.release;

    if (options.exporter) {
      this.exporter = options.exporter;
    } else if (options.disabled) {
      this.exporter = new ConsoleExporter(() => {});
    } else if (options.apiKey) {
      this.exporter = new HttpExporter({
        baseUrl: options.baseUrl ?? 'http://localhost:8787',
        apiKey: options.apiKey,
      });
    } else {
      this.exporter = new ConsoleExporter();
    }

    const interval = options.flushIntervalMs ?? 2_000;
    if (interval > 0 && !options.disabled) {
      this.timer = setInterval(() => {
        void this.flush();
      }, interval);
      // Never keep the event loop alive just for telemetry.
      this.timer.unref?.();
    }
  }

  private log(message: string): void {
    if (this.options.debug) console.log(`[tracelab] ${message}`);
  }

  private fail(error: unknown): void {
    if (this.options.onError) {
      try {
        this.options.onError(error);
      } catch {
        /* the error handler must not throw */
      }
      return;
    }
    this.log(`export failed: ${error instanceof Error ? error.message : String(error)}`);
  }

  /**
   * Run `fn` as a traced operation. The trace is exported when `fn` settles,
   * whether it resolves or rejects.
   */
  async trace<T>(
    name: string,
    fn: (trace: TraceHandle) => Promise<T> | T,
    options: TraceOptions = {},
  ): Promise<T> {
    if (this.options.disabled) return fn(new TraceHandle(this.blankTrace(name, options), this));

    const draft = this.blankTrace(name, options);
    const handle = new TraceHandle(draft, this);
    const context: Context = { trace: draft, stack: [] };
    const timer = startTimer();

    try {
      const result = await this.als.run(context, () => fn(handle));
      if (draft.output === undefined) draft.output = result;
      return result;
    } catch (error) {
      draft.errored = true;
      draft.metadata = {
        ...draft.metadata,
        error: error instanceof Error ? error.message : String(error),
      };
      throw error;
    } finally {
      this.enqueueTrace(draft, timer());
    }
  }

  private blankTrace(name: string, options: TraceOptions): TraceDraft {
    return {
      id: ids.trace(),
      projectId: this.projectId,
      name,
      sessionId: options.sessionId ?? null,
      userId: options.userId ?? null,
      timestamp: nowIso(),
      tags: options.tags ? [...options.tags] : [],
      metadata: options.metadata,
      input: options.input,
      environment: options.environment ?? this.environment ?? null,
      release: options.release ?? this.release ?? null,
      spans: [],
      openSpans: new Set<string>(),
      errored: false,
    };
  }

  private enqueueTrace(draft: TraceDraft, totalMs: number): void {
    const redactionOptions = this.options.redaction ?? {};
    const spans: TraceSpan[] = draft.spans.map((span) => ({
      ...span,
      input: span.input === undefined ? undefined : redact(span.input, redactionOptions),
      output: span.output === undefined ? undefined : redact(span.output, redactionOptions),
      attributes: span.attributes ? redact(span.attributes, redactionOptions) : undefined,
    }));

    const trace: TraceWithSpans = {
      id: draft.id,
      projectId: draft.projectId,
      name: draft.name,
      sessionId: draft.sessionId,
      userId: draft.userId,
      timestamp: draft.timestamp,
      tags: draft.tags,
      metadata: draft.metadata ? redact(draft.metadata, redactionOptions) : undefined,
      input: draft.input === undefined ? undefined : redact(draft.input, redactionOptions),
      output: draft.output === undefined ? undefined : redact(draft.output, redactionOptions),
      environment: draft.environment,
      release: draft.release,
      spans,
    };

    // Surface a computed root duration for dashboards.
    (trace as TraceWithSpans & { durationMs?: number }).durationMs = totalMs;

    this.push(trace);
  }

  private push(trace: TraceWithSpans): void {
    const max = this.options.maxQueueSize ?? 1_000;
    if (this.traceQueue.length >= max) {
      this.traceQueue.shift();
      this.log('queue full, dropped oldest trace');
    }
    this.traceQueue.push(trace);
    if (this.traceQueue.length >= (this.options.maxBatchSize ?? 50)) void this.flush();
  }

  /**
   * Run a nested span against the active trace. Without an active trace this
   * is a no-op wrapper so instrumentation never breaks a code path.
   */
  async span<T>(
    name: string,
    fn: (span: SpanHandle) => Promise<T> | T,
    options: SpanOptions & { type?: SpanType } = {},
  ): Promise<T> {
    const parent = this.als.getStore();
    if (!parent) return fn(new SpanHandle(this.detachedSpan(name, options), this, startTimer()));

    const timer = startTimer();
    // Snapshot the parent stack instead of mutating it: two sibling spans
    // started concurrently must not become parent and child.
    const parentId = parent.stack.at(-1) ?? null;
    const handle = this.openSpan(name, options.type ?? 'tool', options, {
      parent,
      parentId,
      level: parent.stack.length + 1,
      ownerStack: undefined,
    });
    const context: Context = { trace: parent.trace, stack: [...parent.stack, handle.id] };
    try {
      const result = await this.als.run(context, () => fn(handle));
      handle.end({ output: result });
      return result;
    } catch (error) {
      handle.error(error);
      throw error;
    } finally {
      void timer;
    }
  }

  /** Create a span without a parent context. Used when tracing is optional. */
  private detachedSpan(name: string, options: SpanOptions): SpanDraft {
    return {
      id: ids.span(),
      traceId: '',
      parentId: null,
      name,
      type: 'event',
      startTime: nowIso(),
      endTime: null,
      durationMs: null,
      status: 'unset',
      level: 0,
      ...(options.input !== undefined ? { input: options.input } : {}),
      ...(options.attributes ? { attributes: options.attributes } : {}),
    };
  }

  /**
   * Open a span explicitly. Prefer `span()` or `trace.generation()`.
   * The span becomes the current parent until it is closed, so sequential
   * `generation()` calls nest naturally.
   */
  startSpan(name: string, type: SpanType, options: SpanOptions = {}): SpanHandle {
    const context = this.als.getStore();
    if (!context) {
      return new SpanHandle(this.detachedSpan(name, options), this, startTimer());
    }
    return this.openSpan(name, type, options, {
      parent: context,
      parentId: context.stack.at(-1) ?? null,
      level: context.stack.length + 1,
      ownerStack: context.stack,
    });
  }

  /** @internal Shared span construction. */
  private openSpan(
    name: string,
    type: SpanType,
    options: SpanOptions,
    placement: {
      parent: Context;
      parentId: string | null;
      level: number;
      ownerStack?: string[];
    },
  ): SpanHandle {
    const timer = startTimer();
    const draft: SpanDraft = {
      id: ids.span(),
      traceId: placement.parent.trace.id,
      parentId: placement.parentId,
      name,
      type,
      startTime: nowIso(),
      endTime: null,
      durationMs: null,
      status: 'unset',
      level: placement.level,
      ...(options.model ? { model: options.model } : {}),
      ...(options.provider ? { provider: options.provider } : {}),
      ...(options.input !== undefined ? { input: options.input } : {}),
      ...(options.attributes ? { attributes: options.attributes } : {}),
    };
    placement.parent.trace.spans.push(draft);
    placement.parent.trace.openSpans.add(draft.id);
    placement.ownerStack?.push(draft.id);
    return new SpanHandle(draft, this, timer, placement.ownerStack);
  }

  /** @internal Called by SpanHandle on close; pops the ambient stack. */
  closeSpan(span: SpanDraft, ownerStack?: string[]): void {
    span.durationMs = span.durationMs ?? 0;
    span.traceId = span.traceId || '';
    if (ownerStack) {
      const index = ownerStack.lastIndexOf(span.id);
      if (index !== -1) ownerStack.splice(index, 1);
    }
  }

  /** Record a score against a trace or span. */
  score(input: {
    traceId: string;
    spanId?: string;
    name: string;
    value: number | boolean;
    dataType?: ScoreDataType;
    comment?: string;
  }): void {
    if (this.options.disabled) return;
    if (input.traceId === '') {
      this.log('score dropped: no trace id (was a span opened outside trace()?)');
      return;
    }
    const dataType: ScoreDataType =
      input.dataType ?? (typeof input.value === 'boolean' ? 'boolean' : 'numeric');
    const numeric = typeof input.value === 'boolean' ? (input.value ? 1 : 0) : input.value;
    if (dataType === 'numeric' && (numeric < 0 || numeric > 1)) {
      this.log(`score "${input.name}" is outside 0..1; clamping`);
    }
    const score: Score = {
      id: ids.score(),
      projectId: this.projectId,
      traceId: input.traceId,
      spanId: input.spanId ?? null,
      name: input.name,
      value: Math.min(1, Math.max(0, numeric)),
      dataType,
      comment: input.comment ?? null,
      source: 'api',
      evaluatorId: null,
      createdAt: nowIso(),
    };
    this.scoreQueue.push(score);
    if (this.scoreQueue.length >= (this.options.maxBatchSize ?? 50)) void this.flush();
  }

  /** Force a flush. Safe to call concurrently. */
  async flush(): Promise<void> {
    if (this.flushing) return this.flushing;
    if (this.traceQueue.length === 0 && this.scoreQueue.length === 0) return;

    const batch: ExportBatch = {
      traces: this.traceQueue.splice(0, this.traceQueue.length),
      scores: this.scoreQueue.splice(0, this.scoreQueue.length),
    };

    this.flushing = (async () => {
      try {
        await this.exporter.export(batch);
      } catch (error) {
        // Re-queue once, bounded, so a transient outage does not lose data.
        const max = this.options.maxQueueSize ?? 1_000;
        if (this.traceQueue.length + batch.traces.length <= max) {
          this.traceQueue.unshift(...batch.traces);
          this.scoreQueue.unshift(...batch.scores);
        }
        this.fail(error);
      } finally {
        this.flushing = null;
      }
    })();

    return this.flushing;
  }

  /** Flush and release the timer. Call before process exit or in tests. */
  async shutdown(): Promise<void> {
    if (this.closed) return;
    this.closed = true;
    if (this.timer) clearInterval(this.timer);
    this.timer = null;
    await this.flush();
    await this.exporter.shutdown?.();
  }
}

/** Convenience helper: measure a span around an async function. */
export function measured<T>(startIso: string, endIso: string, fn: (ms: number) => T): T {
  return fn(durationMsBetween(startIso, endIso));
}
