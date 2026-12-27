import { describe, expect, it } from 'vitest';
import {
  clearModelPricing,
  computeCostUsd,
  getModelPricing,
  normalizeModelName,
  normalizeUsage,
  setModelPricing,
  sumCost,
} from '../src/cost.js';

describe('normalizeModelName', () => {
  it('strips vendor prefixes and date suffixes', () => {
    expect(normalizeModelName('openai/gpt-4o-mini')).toBe('gpt-4o-mini');
    expect(normalizeModelName('anthropic.claude-3-5-sonnet')).toBe('claude-3-5-sonnet');
    expect(normalizeModelName('gpt-4o-mini-2024-07-18')).toBe('gpt-4o-mini');
    expect(normalizeModelName('GPT-4O')).toBe('gpt-4o');
    expect(normalizeModelName('claude-3-5-sonnet-latest')).toBe('claude-3-5-sonnet');
  });
});

describe('getModelPricing', () => {
  it('resolves aliases to a price', () => {
    expect(getModelPricing('gpt-4o-mini')?.input).toBeDefined();
    expect(getModelPricing('openai/gpt-4o-mini-2024-07-18')).toBeDefined();
  });

  it('prefers the longest matching prefix', () => {
    // gpt-4o-mini must not fall back to gpt-4o pricing.
    const mini = getModelPricing('gpt-4o-mini-2024-07-18');
    const full = getModelPricing('gpt-4o');
    expect(mini).not.toEqual(full);
  });

  it('returns undefined for unknown models', () => {
    expect(getModelPricing('totally-unknown-model')).toBeUndefined();
    expect(getModelPricing(null)).toBeUndefined();
  });
});

describe('normalizeUsage', () => {
  it('derives total tokens', () => {
    expect(normalizeUsage({ input: 10, output: 5 })?.total).toBe(15);
    expect(normalizeUsage({ input: 10, output: 5, total: 99 })?.total).toBe(99);
    expect(normalizeUsage(null)).toBeUndefined();
  });
});

describe('computeCostUsd', () => {
  it('prices input and output separately', () => {
    setModelPricing('test-model', { input: 1, output: 2 });
    const cost = computeCostUsd('test-model', { input: 1_000_000, output: 1_000_000 });
    expect(cost).toBe(3);
    clearModelPricing('test-model');
  });

  it('returns null for unknown models instead of zero', () => {
    expect(computeCostUsd('mystery-model', { input: 1000 })).toBeNull();
    expect(computeCostUsd('gpt-4o', null)).toBeNull();
  });

  it('accounts for cached tokens', () => {
    setModelPricing('cache-model', { input: 10, output: 0, cacheRead: 1 });
    const cost = computeCostUsd('cache-model', { input: 0, cacheRead: 1_000_000 });
    expect(cost).toBe(1);
    clearModelPricing('cache-model');
  });
});

describe('sumCost', () => {
  it('ignores unknown costs', () => {
    expect(sumCost([{ costUsd: 0.1 }, { costUsd: null }, {}, { costUsd: 0.2 }])).toBeCloseTo(0.3);
  });
});
