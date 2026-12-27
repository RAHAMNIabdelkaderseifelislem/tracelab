/**
 * Identifier and clock helpers.
 *
 * IDs are prefixed, URL-safe and lexicographically stable enough for cursor
 * pagination. They are intentionally *not* UUIDs: a 16-char base32 body keeps
 * traces readable in logs while remaining collision-safe at TraceLab scale.
 */
import { randomBytes } from 'node:crypto';

const ALPHABET = '0123456789abcdefghjkmnpqrstvwxyz';

/** Crockford-style base32 without padding. */
export function base32(bytes: Uint8Array): string {
  let bits = 0;
  let value = 0;
  let out = '';
  for (const byte of bytes) {
    value = (value << 8) | byte;
    bits += 8;
    while (bits >= 5) {
      out += ALPHABET[(value >>> (bits - 5)) & 31];
      bits -= 5;
    }
  }
  if (bits > 0) {
    out += ALPHABET[(value << (5 - bits)) & 31];
  }
  return out;
}

/** Create a prefixed random id, e.g. `newId('trc')` -> `trc_01h...`. */
export function newId(prefix: string, byteLength = 10): string {
  return `${prefix}_${base32(randomBytes(byteLength))}`;
}

export const ids = {
  trace: () => newId('trc'),
  span: () => newId('spn'),
  score: () => newId('scr'),
  dataset: () => newId('dst'),
  datasetItem: () => newId('dit'),
  evalRun: () => newId('evr'),
  project: () => newId('prj'),
} as const;

/** Current time as an ISO-8601 string. */
export function nowIso(): string {
  return new Date().toISOString();
}

/**
 * Measure a monotonic duration in milliseconds. Uses `performance.now()` when
 * available so wall-clock adjustments cannot produce negative durations.
 */
export function startTimer(): () => number {
  const t0 =
    typeof performance !== 'undefined' && typeof performance.now === 'function'
      ? performance.now()
      : Date.now();
  return () => {
    const t1 =
      typeof performance !== 'undefined' && typeof performance.now === 'function'
        ? performance.now()
        : Date.now();
    return Math.max(0, Math.round(t1 - t0));
  };
}

/** Milliseconds between two ISO timestamps, never negative. */
export function durationMsBetween(startIso: string, endIso: string): number {
  return Math.max(0, new Date(endIso).getTime() - new Date(startIso).getTime());
}
