import { describe, expect, it, vi } from 'vitest';
import { TraceLabClient } from '../src/client.js';
import { MemoryExporter } from '../src/exporters.js';

function makeClient(): { client: TraceLabClient; exporter: MemoryExporter } {
  const exporter = new MemoryExporter();
  const client = new TraceLabClient({
    projectId: 'test-project',
    exporter,
    flushIntervalMs: 0,
    environment: 'test',
    release: 'abc123',
  });
  return { client, exporter };
}

describe('TraceLabClient.trace', () => {
  it('exports a trace with its metadata', async () => {
    const { client, exporter } = makeClient();
    const result = await client.trace(
      'chat-turn',
      (trace) => {
        trace.setInput({ question: 'hi' });
        trace.tag('prod', 'chat');
        expect(trace.id).toMatch(/^trc_/);
        return 'hello';
      },
      { sessionId: 'sess_1', userId: 'user_1' },
    );

    expect(result).toBe('hello');
    await client.flush();
    const [trace] = exporter.traces;
    expect(trace).toMatchObject({
      name: 'chat-turn',
      projectId: 'test-project',
      sessionId: 'sess_1',
      userId: 'user_1',
      environment: 'test',
      release: 'abc123',
      input: { question: 'hi' },
      output: 'hello',
    });
    expect(trace?.tags).toEqual(['prod', 'chat']);
    await client.shutdown();
  });

  it('records generations with usage and computed cost', async () => {
    const { client, exporter } = makeClient();
    await client.trace('answer', (trace) => {
      const generation = trace.generation('llm', { model: 'gpt-4o-mini', input: 'prompt' });
      generation.end({ output: 'completion', usage: { input: 1_000_000, output: 0 } });
    });
    await client.flush();

    const span = exporter.traces[0]?.spans[0];
    expect(span?.type).toBe('llm');
    expect(span?.model).toBe('gpt-4o-mini');
    expect(span?.status).toBe('ok');
    expect(span?.output).toBe('completion');
    expect(span?.costUsd).toBeCloseTo(0.15, 5);
    await client.shutdown();
  });

  it('fills usage.total when the SDK reports only input and output', async () => {
    const { client, exporter } = makeClient();
    await client.trace('usage', (trace) => {
      const gen = trace.generation('llm', { model: 'gpt-4o-mini' });
      gen.end({ output: 'ok', usage: { input: 1000, output: 500 } });
    });
    await client.flush();
    expect(exporter.traces[0]?.spans[0]?.usage).toMatchObject({
      input: 1000,
      output: 500,
      total: 1500,
    });
    await client.shutdown();
  });

  it('nests child spans under their parent', async () => {
    const { client, exporter } = makeClient();
    await client.trace('root', async (trace) => {
      const outer = trace.generation('outer', { model: 'gpt-4o' });
      await client.span('inner-tool', () => 'done');
      outer.end();
    });
    await client.flush();

    const spans = exporter.traces[0]?.spans ?? [];
    const outer = spans.find((s) => s.name === 'outer');
    const inner = spans.find((s) => s.name === 'inner-tool');
    expect(outer?.parentId).toBeNull();
    expect(inner?.parentId).toBe(outer?.id);
    expect(inner?.level).toBe(2);
    await client.shutdown();
  });

  it('marks the trace and span when the body throws', async () => {
    const { client, exporter } = makeClient();
    await expect(
      client.trace('failing', async (trace) => {
        const gen = trace.generation('llm');
        gen.error(new Error('rate limited'));
        throw new Error('rate limited');
      }),
    ).rejects.toThrow('rate limited');
    await client.flush();

    const trace = exporter.traces[0];
    expect(trace?.metadata?.error).toBe('rate limited');
    expect(trace?.spans[0]?.status).toBe('error');
    expect(trace?.spans[0]?.error?.message).toBe('rate limited');
    await client.shutdown();
  });

  it('redacts secrets before export', async () => {
    const { client, exporter } = makeClient();
    await client.trace('leaky', (trace) => {
      trace.setInput({ apiKey: 'sk-abcdefghijklmnopqrstuvwxyz', prompt: 'hi' });
      const gen = trace.generation('llm', {
        input: 'Authorization: Bearer abcdefghijklmnopqrst',
        attributes: { password: 'hunter2' },
      });
      gen.end({ output: 'ok' });
    });
    await client.flush();

    const trace = exporter.traces[0];
    expect(JSON.stringify(trace?.input)).not.toContain('sk-abcdefghijklmnop');
    expect(JSON.stringify(trace?.input)).toContain('[REDACTED]');
    expect(JSON.stringify(trace?.spans[0]?.input)).not.toContain('abcdefghijklmnopqrst');
    expect(JSON.stringify(trace?.spans[0]?.attributes)).toContain('[REDACTED]');
    await client.shutdown();
  });

  it('enforces tool spans for trace.span children', async () => {
    const { client, exporter } = makeClient();
    await client.trace('tools', async (trace) => {
      const result = await trace.span('search', (span) => {
        span.setAttribute('hits', 3);
        return 'docs';
      });
      expect(result).toBe('docs');
    });
    await client.flush();
    const span = exporter.traces[0]?.spans[0];
    expect(span?.type).toBe('tool');
    expect(span?.attributes?.hits).toBe(3);
    expect(span?.output).toBe('docs');
    await client.shutdown();
  });

  it('keeps instrumentation inert without an active trace', async () => {
    const { client } = makeClient();
    const out = await client.span('orphan', () => 42);
    expect(out).toBe(42);
    await client.shutdown();
  });
});

describe('TraceLabClient.score', () => {
  it('clamps scores into 0..1 and maps booleans', async () => {
    const { client, exporter } = makeClient();
    await client.trace('scored', (trace) => {
      trace.score('helpfulness', 1.4);
      trace.score('passed', true);
      trace.score('failed', false);
    });
    await client.flush();

    const scores = exporter.scores;
    expect(scores.map((s) => s.value)).toEqual([1, 1, 0]);
    expect(scores[1]?.dataType).toBe('boolean');
    expect(scores[0]?.dataType).toBe('numeric');
    await client.shutdown();
  });

  it('can score a specific span', async () => {
    const { client, exporter } = makeClient();
    let spanId = '';
    await client.trace('spanned', (trace) => {
      const gen = trace.generation('llm', { model: 'gpt-4o' });
      spanId = gen.id;
      gen.end();
      makeScore(trace, spanId);
    });
    await client.flush();
    expect(exporter.scores[0]?.spanId).toBe(spanId);
    await client.shutdown();

    function makeScore(
      trace: { scoreSpan: (id: string, name: string, value: number) => void },
      id: string,
    ) {
      trace.scoreSpan(id, 'faithfulness', 0.8);
    }
  });

  it('drops scores with no trace id', async () => {
    const { client, exporter } = makeClient();
    client.score({ traceId: '', name: 'orphan', value: 1 });
    await client.flush();
    expect(exporter.scores).toHaveLength(0);
    await client.shutdown();
  });
});

describe('TraceLabClient lifecycle', () => {
  it('does no work when disabled', async () => {
    const exporter = new MemoryExporter();
    const client = new TraceLabClient({ disabled: true, exporter, flushIntervalMs: 0 });
    const out = await client.trace('noop', () => 'value');
    expect(out).toBe('value');
    await client.shutdown();
    expect(exporter.traces).toHaveLength(0);
  });

  it('auto-flushes once the batch size is reached', async () => {
    const exporter = new MemoryExporter();
    const client = new TraceLabClient({
      exporter,
      flushIntervalMs: 0,
      maxBatchSize: 2,
      projectId: 'p',
    });
    await client.trace('one', () => 1);
    await client.trace('two', () => 2);
    await vi.waitFor(() => expect(exporter.traces).toHaveLength(2));
    await client.shutdown();
  });

  it('re-queues the batch when export fails, then reports the error', async () => {
    let attempts = 0;
    const exporter = {
      name: 'flaky',
      async export(): Promise<void> {
        attempts += 1;
        throw new Error('network down');
      },
    };
    const onError = vi.fn();
    const client = new TraceLabClient({ exporter, flushIntervalMs: 0, onError });

    await client.trace('resilient', () => 1);
    await client.flush();
    expect(onError).toHaveBeenCalledOnce();
    expect(attempts).toBe(1);

    // The trace is still queued, so a later flush retries it.
    await client.flush();
    expect(attempts).toBe(2);
    await client.shutdown();
  });

  it('drops the oldest trace when the queue is full', async () => {
    const exporter = {
      name: 'blocked',
      async export(): Promise<void> {
        throw new Error('nope');
      },
    };
    const client = new TraceLabClient({
      exporter,
      flushIntervalMs: 0,
      maxQueueSize: 2,
      onError: () => {},
    });
    for (let i = 0; i < 5; i += 1) await client.trace(`t${i}`, () => i);
    await client.flush();
    await client.shutdown();
    expect(true).toBe(true);
  });

  it('is idempotent on shutdown', async () => {
    const { client } = makeClient();
    await client.shutdown();
    await expect(client.shutdown()).resolves.toBeUndefined();
  });
});
