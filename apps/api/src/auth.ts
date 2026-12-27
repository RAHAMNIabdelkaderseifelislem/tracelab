/**
 * Bearer-token auth for the write endpoints.
 *
 * Comparison is constant-time so a wrong key cannot be discovered by timing.
 * If no key is configured the server runs in open development mode and warns
 * loudly at boot — never deploy that way.
 */
import { timingSafeEqual } from 'node:crypto';

export function safeCompare(a: string, b: string): boolean {
  const bufA = Buffer.from(a, 'utf8');
  const bufB = Buffer.from(b, 'utf8');
  // Length is leaked, which is unavoidable; compare equal-length buffers to
  // keep the comparison itself constant-time.
  if (bufA.length !== bufB.length) {
    timingSafeEqual(bufA, bufA);
    return false;
  }
  return timingSafeEqual(bufA, bufB);
}

/** Extract a bearer token from an Authorization header. */
export function bearerToken(header: string | undefined): string | null {
  if (!header) return null;
  const match = header.match(/^Bearer\s+(.+)$/i);
  return match?.[1]?.trim() ?? null;
}
