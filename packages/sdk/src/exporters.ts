/**
 * Exporters ship completed telemetry out of the process.
 *
 * Two rules:
 *   1. Exporting must never crash the host application.
 *   2. Nothing is exported unless a transport is configured.
 */
import type { Score, TraceWithSpans } from '@tracelab/core';

export interface ExportBatch {
  traces: TraceWithSpans[];
  scores: Score[];
}

export interface Exporter {
  /** Transport name, used in logs. */
  readonly name: string;
  /** Deliver a batch. Throwing is allowed; the client will retry. */
  export(batch: ExportBatch): Promise<void>;
  /** Release resources. Called by `client.shutdown()`. */
  shutdown?(): Promise<void>;
}

/** Collects batches in memory. Used by tests and local notebooks. */
export class MemoryExporter implements Exporter {
  readonly name = 'memory';
  readonly traces: TraceWithSpans[] = [];
  readonly scores: Score[] = [];
  calls = 0;

  async export(batch: ExportBatch): Promise<void> {
    this.calls += 1;
    this.traces.push(...batch.traces);
    this.scores.push(...batch.scores);
  }
}

/** Prints batches to the console. Useful when you have no backend yet. */
export class ConsoleExporter implements Exporter {
  readonly name = 'console';
  constructor(private readonly log: (message: string) => void = console.log) {}

  async export(batch: ExportBatch): Promise<void> {
    for (const trace of batch.traces) {
      this.log(
        `[tracelab] trace ${trace.id} "${trace.name}" spans=${trace.spans.length} env=${trace.environment ?? '-'}`,
      );
    }
    for (const score of batch.scores) {
      this.log(`[tracelab] score ${score.name}=${score.value} trace=${score.traceId}`);
    }
  }
}

export interface HttpExporterOptions {
  /** API root, e.g. `https://tracelab.example.com`. */
  baseUrl: string;
  /** Shared secret sent as `Authorization: Bearer <apiKey>`. */
  apiKey?: string;
  /** Per-request timeout. Default 5_000 ms. */
  timeoutMs?: number;
  /** Retries per request (exponential backoff). Default 2. */
  retries?: number;
  /** Injectable fetch for testing or for non-Node runtimes. */
  fetchImpl?: typeof fetch;
}

export class HttpExporterError extends Error {
  constructor(
    message: string,
    readonly status?: number,
  ) {
    super(message);
    this.name = 'HttpExporterError';
  }
}

const sleep = (ms: number): Promise<void> => new Promise((resolve) => setTimeout(resolve, ms));

/** POSTs batches to the TraceLab API with bounded retries. */
export class HttpExporter implements Exporter {
  readonly name = 'http';
  private readonly baseUrl: string;
  private readonly timeoutMs: number;
  private readonly retries: number;
  private readonly fetchImpl: typeof fetch;

  constructor(private readonly options: HttpExporterOptions) {
    this.baseUrl = options.baseUrl.replace(/\/+$/, '');
    this.timeoutMs = options.timeoutMs ?? 5_000;
    this.retries = options.retries ?? 2;
    this.fetchImpl = options.fetchImpl ?? globalThis.fetch.bind(globalThis);
  }

  private async post(path: string, body: unknown): Promise<void> {
    let lastError: unknown;
    for (let attempt = 0; attempt <= this.retries; attempt += 1) {
      const controller = new AbortController();
      const timer = setTimeout(() => controller.abort(), this.timeoutMs);
      try {
        const headers: Record<string, string> = { 'content-type': 'application/json' };
        if (this.options.apiKey) headers.authorization = `Bearer ${this.options.apiKey}`;
        const res = await this.fetchImpl(`${this.baseUrl}${path}`, {
          method: 'POST',
          headers,
          body: JSON.stringify(body),
          signal: controller.signal,
        });
        if (res.ok) return;
        // 4xx other than 429 will never succeed on retry.
        if (res.status >= 400 && res.status < 500 && res.status !== 429) {
          throw new HttpExporterError(`TraceLab rejected the batch (${res.status})`, res.status);
        }
        throw new HttpExporterError(`TraceLab responded ${res.status}`, res.status);
      } catch (error) {
        lastError = error;
        if (
          error instanceof HttpExporterError &&
          error.status &&
          error.status < 500 &&
          error.status !== 429
        ) {
          throw error;
        }
        if (attempt < this.retries) await sleep(2 ** attempt * 100);
      } finally {
        clearTimeout(timer);
      }
    }
    throw lastError instanceof Error ? lastError : new Error(String(lastError));
  }

  async export(batch: ExportBatch): Promise<void> {
    if (batch.traces.length > 0) {
      await this.post('/v1/ingest', { traces: batch.traces });
    }
    if (batch.scores.length > 0) {
      await this.post('/v1/scores', { scores: batch.scores });
    }
  }
}
