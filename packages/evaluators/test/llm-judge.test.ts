import { describe, expect, it, vi } from 'vitest';
import { buildJudgePrompt, llmJudge, parseJudgeReply } from '../src/llm-judge.js';

describe('parseJudgeReply', () => {
  it('parses a JSON reply', () => {
    expect(parseJudgeReply('{"score": 8, "reason": "well grounded"}', 10)).toEqual({
      score: 8,
      reason: 'well grounded',
    });
  });

  it('parses JSON wrapped in prose or a code fence', () => {
    const reply = 'Sure.\n```json\n{"score": 6, "reason": "ok"}\n```';
    expect(parseJudgeReply(reply, 10)?.score).toBe(6);
  });

  it('parses labelled scores', () => {
    expect(parseJudgeReply('Score: 7', 10)?.score).toBe(7);
    expect(parseJudgeReply('rating = 0.8', 1)?.score).toBe(0.8);
  });

  it('rescaled ratios to the target scale', () => {
    // 4/5 on a 10-point scale is 8.
    expect(parseJudgeReply('I give it 4/5', 10)?.score).toBe(8);
    // 8/10 is already expressed on the requested scale.
    expect(parseJudgeReply('8/10', 10)?.score).toBe(8);
  });

  it('falls back to the first number', () => {
    expect(parseJudgeReply('It deserves a 9 overall', 10)?.score).toBe(9);
  });

  it('returns null when there is no number', () => {
    expect(parseJudgeReply('I cannot evaluate this.', 10)).toBeNull();
    expect(parseJudgeReply('   ', 10)).toBeNull();
  });

  it('clamps out-of-range values', () => {
    expect(parseJudgeReply('{"score": 42}', 10)?.score).toBe(10);
    expect(parseJudgeReply('{"score": -3}', 10)?.score).toBe(0);
  });
});

describe('buildJudgePrompt', () => {
  it('includes rubric, input, reference and output', () => {
    const prompt = buildJudgePrompt(
      { input: 'What is 2+2?', expected: '4', output: '4' },
      { model: 'm', rubric: 'Correctness matters.', judge: () => '' },
    );
    expect(prompt).toContain('Correctness matters.');
    expect(prompt).toContain('What is 2+2?');
    expect(prompt).toContain('Reference answer');
    expect(prompt).toContain('## Output to evaluate');
    expect(prompt).toContain('{"score": <number>');
  });

  it('can omit the reference answer', () => {
    const prompt = buildJudgePrompt(
      { input: 'q', expected: 'ref', output: 'o' },
      { model: 'm', rubric: 'r', judge: () => '', includeExpected: false },
    );
    expect(prompt).not.toContain('Reference answer');
  });

  it('truncates oversized payloads', () => {
    const prompt = buildJudgePrompt(
      { input: 'q', output: 'x'.repeat(100) },
      { model: 'm', rubric: 'r', judge: () => '', maxSectionChars: 10 },
    );
    expect(prompt).toContain('…');
    expect(prompt.length).toBeLessThan(600);
  });
});

describe('llmJudge', () => {
  const base = {
    model: 'judge-model',
    rubric: 'Is it correct?',
    judge: () => '{"score": 9, "reason": "correct"}',
  };

  it('normalises the judge score onto 0..1', async () => {
    const out = await llmJudge(base).evaluate({ input: 'q', output: 'a' });
    expect(out.score).toBeCloseTo(0.9);
    expect(out.passed).toBe(true);
    expect(out.reason).toBe('correct');
  });

  it('fails below the pass threshold', async () => {
    const out = await llmJudge({ ...base, judge: () => '{"score": 2}' }).evaluate({
      input: 'q',
      output: 'a',
    });
    expect(out.score).toBeCloseTo(0.2);
    expect(out.passed).toBe(false);
  });

  it('respects a custom threshold', async () => {
    const out = await llmJudge({
      ...base,
      judge: () => '{"score": 5}',
      passThreshold: 0.9,
    }).evaluate({
      input: 'q',
      output: 'a',
    });
    expect(out.score).toBeCloseTo(0.5);
    expect(out.passed).toBe(false);
  });

  it('supports a 0..1 scale', async () => {
    const out = await llmJudge({ ...base, scale: 1, judge: () => '{"score": 0.75}' }).evaluate({
      input: 'q',
      output: 'a',
    });
    expect(out.score).toBeCloseTo(0.75);
  });

  it('reports an unparseable reply instead of throwing', async () => {
    const out = await llmJudge({ ...base, judge: () => 'no idea' }).evaluate({
      input: 'q',
      output: 'a',
    });
    expect(out).toMatchObject({ score: 0, passed: false });
    expect(out.reason).toContain('no parseable score');
  });

  it('passes the model and context to the transport', async () => {
    const judge = vi.fn(async () => '{"score": 10}');
    await llmJudge({ ...base, judge }).evaluate({ input: 'q', output: 'a' });
    expect(judge).toHaveBeenCalledOnce();
    const request = judge.mock.calls[0]?.[0] as unknown as { model: string; prompt: string };
    expect(request.model).toBe('judge-model');
    expect(request.prompt).toContain('Is it correct?');
  });

  it('propagates transport failures so the runner can record them', async () => {
    const judge = llmJudge({
      ...base,
      judge: () => {
        throw new Error('provider 500');
      },
    });
    await expect(judge.evaluate({ input: 'q', output: 'a' })).rejects.toThrow('provider 500');
  });
});
