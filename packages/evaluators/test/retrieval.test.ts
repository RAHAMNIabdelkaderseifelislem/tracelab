import { describe, expect, it, vi } from 'vitest';
import { contextPrecision, contextRecall, groundedness } from '../src/retrieval.js';

describe('retrieval metrics', () => {
  it('calculates precision and recall over distinct IDs', () => {
    const retrieved = ['a', 'b', 'b'];
    const relevant = ['b', 'c', 'c'];
    expect(contextPrecision(retrieved, relevant)).toBe(0.5);
    expect(contextRecall(retrieved, relevant)).toBe(0.5);
    expect(retrieved).toEqual(['a', 'b', 'b']);
  });

  it('returns zero when a denominator is empty and handles complete or disjoint sets', () => {
    expect(contextPrecision([], ['a'])).toBe(0);
    expect(contextRecall(['a'], [])).toBe(0);
    expect(contextPrecision(['a'], ['a'])).toBe(1);
    expect(contextRecall(['a'], ['b'])).toBe(0);
  });
});

describe('groundedness', () => {
  it('includes the evidence and citation rubric in the judge request', async () => {
    const judge = vi.fn(
      async (_request: { prompt: string; context: unknown }) =>
        '{"score": 8, "reason": "supported"}',
    );
    const context = {
      input: 'When?',
      output: 'Tomorrow [1]',
      metadata: { retrievedContexts: ['[1] It is tomorrow.'] },
    };
    const result = await groundedness({ model: 'stub', judge }).evaluate(context);
    expect(result).toMatchObject({ score: 0.8, passed: true, reason: 'supported' });
    expect(judge.mock.calls[0]?.[0].prompt).toContain('[1] It is tomorrow.');
    expect(judge.mock.calls[0]?.[0].prompt).toContain('citation');
    expect(judge.mock.calls[0]?.[0].prompt).toContain('Tomorrow [1]');
    expect(judge.mock.calls[0]?.[0].context).toBe(context);
  });

  it('fails without valid evidence and does not call the judge', async () => {
    const judge = vi.fn(() => '{"score": 10}');
    const evaluator = groundedness({ model: 'stub', judge });
    for (const docs of [undefined, [], [''], [42]]) {
      const result = await evaluator.evaluate({
        input: 'q',
        output: 'a',
        metadata: { retrievedContexts: docs },
      });
      expect(result).toMatchObject({ score: 0, passed: false });
    }
    expect(judge).not.toHaveBeenCalled();
  });
});
