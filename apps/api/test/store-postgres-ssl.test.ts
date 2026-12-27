/**
 * TLS selection for the PostgreSQL store.
 *
 * Regression test for a real failure: a self-hosted PostgreSQL without TLS
 * refused every connection with "The server does not support SSL connections",
 * because the store forced `ssl` on unconditionally. `sslmode` in the
 * connection string now decides, the way libpq does.
 */
import { describe, expect, it } from 'vitest';
import { resolveSsl } from '../src/store-postgres.js';

const url = (query: string): string => `postgresql://user:pass@db.internal:5432/tracelab${query}`;

describe('resolveSsl', () => {
  it('keeps the managed-provider default when no sslmode is given', () => {
    // Managed providers present a CA the runtime does not trust by default.
    expect(resolveSsl(url(''), undefined)).toEqual({ rejectUnauthorized: false });
  });

  it('disables TLS for sslmode=disable, so self-hosted Postgres works', () => {
    expect(resolveSsl(url('?sslmode=disable'), undefined)).toBeUndefined();
    expect(resolveSsl(url('?sslmode=allow'), undefined)).toBeUndefined();
    expect(resolveSsl(url('?sslmode=prefer'), undefined)).toBeUndefined();
  });

  it('honours explicit sslmode=require and verified modes', () => {
    expect(resolveSsl(url('?sslmode=require'), undefined)).toEqual({ rejectUnauthorized: false });
    expect(resolveSsl(url('?sslmode=verify-full'), undefined)).toEqual({
      rejectUnauthorized: true,
    });
  });

  it('lets an explicit option win over the URL', () => {
    expect(resolveSsl(url('?sslmode=require'), false)).toBeUndefined();
  });

  it('does not throw on a connection string it cannot parse', () => {
    expect(resolveSsl('host=db.internal dbname=tracelab', undefined)).toEqual({
      rejectUnauthorized: false,
    });
  });
});
