import { describe, expect, it } from 'vitest';
import { REDACTED, isSecretKey, redact, redactString } from '../src/redact.js';

describe('isSecretKey', () => {
  it('flags credential-shaped keys', () => {
    for (const key of [
      'api_key',
      'apiKey',
      'openai_api_key',
      'Authorization',
      'access_token',
      'client_secret',
      'password',
      'session_id',
      'x-signature',
    ]) {
      expect(isSecretKey(key), key).toBe(true);
    }
  });

  it('leaves ordinary keys alone', () => {
    for (const key of ['model', 'input', 'user_id', 'prompt', 'tokens', 'temperature']) {
      expect(isSecretKey(key), key).toBe(false);
    }
  });
});

describe('redactString', () => {
  it('scrubs provider key shapes', () => {
    expect(redactString('key is sk-abcdefghijklmnopqrstuvwx')).toBe(`key is ${REDACTED}`);
    expect(redactString('token ghp_0123456789abcdefghij')).toBe(`token ${REDACTED}`);
  });

  it('keeps the auth scheme prefix for readability', () => {
    expect(redactString('Authorization: Bearer abcdefghijklmnop')).toBe(
      `Authorization: Bearer ${REDACTED}`,
    );
  });

  it('truncates long strings', () => {
    const out = redactString('x'.repeat(50), { maxStringLength: 10 });
    expect(out.startsWith('xxxxxxxxxx')).toBe(true);
    expect(out).toContain('[truncated 40 chars]');
  });
});

describe('payment card numbers', () => {
  // Added in review: a raw ingest stored a PAN verbatim. Both SDKs now carry
  // the same Luhn-checked rule, and both suites pin the same corpus.
  it.each([
    ['visa spaced', 'card 4111 1111 1111 1111 ok'],
    ['visa compact', 'pan 4111111111111111 ok'],
    ['amex', 'amex 378282246310005 ok'],
    ['mastercard', 'mc 5555555555554444 ok'],
  ])('redacts %s', (_label, input) => {
    expect(redactString(input)).toContain(REDACTED);
  });

  it.each([
    ['epoch in milliseconds', 'at 1798446304220 ok'],
    ['compact timestamp', 'ts 20261228090001 ok'],
    ['snowflake id', 'id 1234567890123456789 ok'],
    ['16 digits failing Luhn', 'order 1234567890123456 ok'],
    ['iso timestamp', 'ts 2026-12-28T09:00:01.000Z ok'],
  ])('leaves %s alone', (_label, input) => {
    expect(redactString(input)).toBe(input);
  });
});

describe('redact', () => {
  it('replaces secret-keyed values wholesale', () => {
    const out = redact({ apiKey: 'sk-live-secret', model: 'gpt-4o' });
    expect(out.apiKey).toBe(REDACTED);
    expect(out.model).toBe('gpt-4o');
  });

  it('handles cycles without throwing', () => {
    const node: Record<string, unknown> = { name: 'root' };
    node.self = node;
    const out = redact(node) as Record<string, unknown>;
    expect(out.name).toBe('root');
    expect(out.self).toBe('[CIRCULAR]');
  });

  it('caps depth and array length', () => {
    const deep = { a: { b: { c: { d: 'x' } } } };
    expect(JSON.stringify(redact(deep, { maxDepth: 2 }))).toContain('max-depth');
    const wide = { list: Array.from({ length: 10 }, (_, i) => i) };
    const out = redact(wide, { maxArrayLength: 3 });
    expect(out.list).toHaveLength(4);
    expect(out.list[3]).toContain('TRUNCATED');
  });

  it('normalises Error and Date values', () => {
    const out = redact({ when: new Date('2026-01-01T00:00:00.000Z'), err: new Error('boom') });
    expect(out.when).toBe('2026-01-01T00:00:00.000Z');
    expect(out.err).toEqual({ type: 'Error', message: 'boom' });
  });

  it('preserves numbers, booleans and null', () => {
    expect(redact({ n: 1, b: true, z: null })).toEqual({ n: 1, b: true, z: null });
  });
});
