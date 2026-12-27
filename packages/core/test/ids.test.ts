import { describe, expect, it } from 'vitest';
import { base32, durationMsBetween, ids, newId, startTimer } from '../src/ids.js';

describe('ids', () => {
  it('prefixes generated ids', () => {
    expect(newId('trc')).toMatch(/^trc_[0-9a-z]{16}$/);
    expect(ids.span()).toMatch(/^spn_/);
  });

  it('is collision resistant over many calls', () => {
    const seen = new Set<string>();
    for (let i = 0; i < 5_000; i += 1) seen.add(ids.trace());
    expect(seen.size).toBe(5_000);
  });

  it('encodes base32 without padding', () => {
    expect(base32(new Uint8Array([0]))).toHaveLength(2);
    expect(base32(new Uint8Array([255, 255]))).toMatch(/^[0-9a-z]+$/);
  });
});

describe('timing', () => {
  it('never returns a negative duration', () => {
    expect(startTimer()()).toBeGreaterThanOrEqual(0);
    expect(durationMsBetween('2026-01-01T00:00:05.000Z', '2026-01-01T00:00:01.000Z')).toBe(0);
    expect(durationMsBetween('2026-01-01T00:00:00.000Z', '2026-01-01T00:00:01.500Z')).toBe(1500);
  });
});
