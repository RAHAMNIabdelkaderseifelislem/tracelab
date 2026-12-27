import type { Score, TraceWithSpans } from '@tracelab/core';
import { describe, expect, it, vi } from 'vitest';
import {
  ConsoleExporter,
  HttpExporter,
  HttpExporterError,
  MemoryExporter,
} from '../src/exporters.js';

const trace: TraceWithSpans = {
  id: 'trc_1',
  projectId: 'p',
  name: 'n',
  timestamp: '2026-01-01T00:00:00.000Z',
  tags: [],
  spans: [],
};

const score: Score = {
  id: 'scr_1',
  projectId: 'p',
  traceId: 'trc_1',
  name: 'q',
  value: 1,
  dataType: 'numeric',
  source: 'api',
  createdAt: '2026-01-01T00:00:00.000Z',
};

function response(status: number): Response {
  return new Response('{}', { status });
}

describe('MemoryExporter', () => {
  it('accumulates batches', async () => {
    const exporter = new MemoryExporter();
    await exporter.export({ traces: [trace], scores: [score] });
    await exporter.export({ traces: [trace], scores: [] });
    expect(exporter.calls).toBe(2);
    expect(exporter.traces).toHaveLength(2);
    expect(exporter.scores).toHaveLength(1);
  });
});

describe('ConsoleExporter', () => {
  it('logs trace and score summaries only', async () => {
    const lines: string[] = [];
    await new ConsoleExporter((message) => lines.push(message)).export({
      traces: [trace],
      scores: [score],
    });
    expect(lines).toHaveLength(2);
    expect(lines[0]).toContain('trc_1');
  });
});

describe('HttpExporter', () => {
  it('posts traces and scores to the API', async () => {
    const fetchImpl = vi.fn(async () => response(202));
    const exporter = new HttpExporter({
      baseUrl: 'https://api.test/',
      apiKey: 'secret-key',
      fetchImpl: fetchImpl as unknown as typeof fetch,
    });

    await exporter.export({ traces: [trace], scores: [score] });

    expect(fetchImpl).toHaveBeenCalledTimes(2);
    const [url, init] = fetchImpl.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe('https://api.test/v1/ingest');
    expect(init.method).toBe('POST');
    expect((init.headers as Record<string, string>).authorization).toBe('Bearer secret-key');
    const [scoreUrl] = fetchImpl.mock.calls[1] as unknown as [string];
    expect(scoreUrl).toBe('https://api.test/v1/scores');
  });

  it('skips requests for empty batches', async () => {
    const fetchImpl = vi.fn(async () => response(202));
    const exporter = new HttpExporter({
      baseUrl: 'https://api.test',
      fetchImpl: fetchImpl as unknown as typeof fetch,
    });
    await exporter.export({ traces: [], scores: [] });
    expect(fetchImpl).not.toHaveBeenCalled();
  });

  it('retries transient failures', async () => {
    const fetchImpl = vi
      .fn()
      .mockResolvedValueOnce(response(503))
      .mockResolvedValueOnce(response(202));
    const exporter = new HttpExporter({
      baseUrl: 'https://api.test',
      retries: 1,
      fetchImpl: fetchImpl as unknown as typeof fetch,
    });
    await exporter.export({ traces: [trace], scores: [] });
    expect(fetchImpl).toHaveBeenCalledTimes(2);
  });

  it('does not retry client errors', async () => {
    const fetchImpl = vi.fn(async () => response(401));
    const exporter = new HttpExporter({
      baseUrl: 'https://api.test',
      retries: 3,
      fetchImpl: fetchImpl as unknown as typeof fetch,
    });
    await expect(exporter.export({ traces: [trace], scores: [] })).rejects.toBeInstanceOf(
      HttpExporterError,
    );
    expect(fetchImpl).toHaveBeenCalledTimes(1);
  });

  it('gives up after the retry budget', async () => {
    const fetchImpl = vi.fn(async () => response(500));
    const exporter = new HttpExporter({
      baseUrl: 'https://api.test',
      retries: 2,
      fetchImpl: fetchImpl as unknown as typeof fetch,
    });
    await expect(exporter.export({ traces: [trace], scores: [] })).rejects.toThrow('500');
    expect(fetchImpl).toHaveBeenCalledTimes(3);
  });
});
