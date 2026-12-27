import { describe, expect, it } from 'vitest';
import {
  contains,
  costBudget,
  exactMatch,
  jsonSchema,
  latencyBudget,
  numericRange,
  regexMatch,
} from '../src/deterministic.js';

describe('exactMatch', () => {
  const evaluator = exactMatch();

  it('passes identical strings ignoring case and whitespace', async () => {
    const out = await evaluator.evaluate({ input: 'q', output: '  Paris ', expected: 'paris' });
    expect(out).toMatchObject({ score: 1, passed: true });
  });

  it('fails a mismatch and explains why', async () => {
    const out = await evaluator.evaluate({ input: 'q', output: 'Lyon', expected: 'Paris' });
    expect(out.passed).toBe(false);
    expect(out.reason).toContain('paris');
  });

  it('fails when the dataset row has no expected value', async () => {
    const out = await evaluator.evaluate({ input: 'q', output: 'x' });
    expect(out).toMatchObject({ score: 0, passed: false });
  });

  it('honours caseSensitive', async () => {
    const strict = exactMatch({ caseSensitive: true });
    expect((await strict.evaluate({ input: 'q', output: 'Paris', expected: 'paris' })).passed).toBe(
      false,
    );
  });

  it('compares structured output structurally', async () => {
    const out = await evaluator.evaluate({ input: 'q', output: { a: 1 }, expected: { a: 1 } });
    expect(out.passed).toBe(true);
  });
});

describe('contains', () => {
  it('scores partial coverage', async () => {
    const out = await contains({ requireAll: false }).evaluate({
      input: 'q',
      output: 'refund issued and email sent',
      expected: ['refund', 'invoice'],
    });
    expect(out.score).toBe(0.5);
    expect(out.passed).toBe(true);
  });

  it('requires every needle by default', async () => {
    const out = await contains().evaluate({
      input: 'q',
      output: 'refund issued',
      expected: ['refund', 'invoice'],
    });
    expect(out.passed).toBe(false);
    expect(out.reason).toContain('missing');
  });

  it('ignores non-string expectations', async () => {
    const out = await contains().evaluate({ input: 'q', output: 'x', expected: [1, 2] });
    expect(out).toMatchObject({ score: 0, passed: false });
  });
});

describe('regexMatch', () => {
  it('matches case-insensitively by default', async () => {
    expect(
      (await regexMatch('^paris').evaluate({ input: 'q', output: 'Paris, France' })).passed,
    ).toBe(true);
  });

  it('respects explicit flags', async () => {
    expect(
      (await regexMatch('^paris', { flags: '' }).evaluate({ input: 'q', output: 'Paris' })).passed,
    ).toBe(false);
  });
});

describe('jsonSchema', () => {
  const schema = {
    type: 'object',
    required: ['answer', 'confidence'],
    properties: { answer: { type: 'string' }, confidence: { type: 'number', maximum: 1 } },
  };

  it('accepts valid JSON strings', async () => {
    const out = await jsonSchema(schema).evaluate({
      input: 'q',
      output: '{"answer":"yes","confidence":0.9}',
    });
    expect(out).toMatchObject({ score: 1, passed: true });
  });

  it('rejects unparseable output', async () => {
    const out = await jsonSchema(schema).evaluate({ input: 'q', output: 'not json' });
    expect(out.reason).toContain('not valid JSON');
  });

  it('names the offending path', async () => {
    const out = await jsonSchema(schema).evaluate({
      input: 'q',
      output: { answer: 'yes', confidence: 5 },
    });
    expect(out.passed).toBe(false);
    expect(out.reason).toContain('/confidence');
  });
});

describe('numericRange', () => {
  it('reads numbers out of prose', async () => {
    const out = await numericRange({ min: 0.8 }).evaluate({ input: 'q', output: 'score=0.93' });
    expect(out).toMatchObject({ score: 1, passed: true });
  });

  it('reads numbers from metadata', async () => {
    const out = await numericRange({ fromMetadata: 'faithfulness', min: 0.5 }).evaluate({
      input: 'q',
      output: 'x',
      metadata: { faithfulness: 0.71 },
    });
    expect(out.passed).toBe(true);
  });

  it('fails without a number', async () => {
    expect((await numericRange({ min: 0 }).evaluate({ input: 'q', output: 'none' })).passed).toBe(
      false,
    );
  });

  it('enforces the upper bound', async () => {
    const out = await numericRange({ max: 1 }).evaluate({ input: 'q', output: 5 });
    expect(out.passed).toBe(false);
    expect(out.reason).toContain('outside');
  });
});

describe('latencyBudget', () => {
  it('gives full marks inside the budget', async () => {
    const out = await latencyBudget(1000).evaluate({ input: 'q', output: 'x', latencyMs: 400 });
    expect(out.score).toBe(1);
  });

  it('degrades linearly past the budget', async () => {
    const out = await latencyBudget(1000).evaluate({ input: 'q', output: 'x', latencyMs: 1500 });
    expect(out.score).toBeCloseTo(0.5);
    expect(out.passed).toBe(true);
  });

  it('fails when far over budget', async () => {
    const out = await latencyBudget(1000).evaluate({ input: 'q', output: 'x', latencyMs: 4000 });
    expect(out.score).toBe(0);
    expect(out.passed).toBe(false);
  });

  it('fails without latency data', async () => {
    expect((await latencyBudget(1000).evaluate({ input: 'q', output: 'x' })).passed).toBe(false);
  });
});

describe('costBudget', () => {
  it('passes inside budget', async () => {
    const out = await costBudget(0.01).evaluate({ input: 'q', output: 'x', costUsd: 0.002 });
    expect(out.passed).toBe(true);
  });

  it('handles a zero budget', async () => {
    expect((await costBudget(0).evaluate({ input: 'q', output: 'x', costUsd: 0 })).passed).toBe(
      true,
    );
    expect((await costBudget(0).evaluate({ input: 'q', output: 'x', costUsd: 0.5 })).passed).toBe(
      false,
    );
  });

  it('fails without cost data', async () => {
    expect((await costBudget(1).evaluate({ input: 'q', output: 'x' })).passed).toBe(false);
  });
});
