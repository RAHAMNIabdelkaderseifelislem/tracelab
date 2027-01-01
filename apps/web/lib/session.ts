/**
 * Browser session handling for the v0.8.0 user surfaces (login, members,
 * retention, adversarial packs).
 *
 * The wizard's machine key never reaches the browser (see
 * `app/api/eval/[...path]/route.ts`). A *user session* token is different by
 * design: it identifies the logged-in person, expires, and can be revoked —
 * so it may live in the browser. The proxy forwards it when present and
 * falls back to the server-held project key when absent, which is how the
 * (key-driven) wizard and these (person-driven) pages share one door.
 */
import { useEffect, useState } from 'react';

export interface Member {
  id: string;
  email: string;
  role: 'viewer' | 'annotator' | 'admin';
  displayName: string | null;
  createdAt: string | null;
  lastLoginAt: string | null;
}

export interface Me {
  mode: string;
  role: string;
  orgId: string;
  projectId: string;
  projectSlug: string;
  keyId: string | null;
  memberId: string | null;
  member?: Member;
}

export interface ApiErrorBody {
  error?: string;
  message?: string;
  issues?: { path: string; message: string }[];
}

export type CallResult<T> =
  | { ok: true; data: T; status: number }
  | { ok: false; status: number; error: ApiErrorBody };

const TOKEN_KEY = 'tracelab.session';

export function getSessionToken(): string | null {
  if (typeof window === 'undefined') return null;
  try {
    return window.localStorage.getItem(TOKEN_KEY);
  } catch {
    return null;
  }
}

export function setSessionToken(token: string | null): void {
  if (typeof window === 'undefined') return;
  try {
    if (token) window.localStorage.setItem(TOKEN_KEY, token);
    else window.localStorage.removeItem(TOKEN_KEY);
  } catch {
    // Storage can be unavailable (private mode); the session simply won't persist.
  }
}

/**
 * One call through the eval proxy, carrying the session token when logged in.
 * Mirrors the wizard's `call` helper, plus the credential the wizard never had.
 */
export async function sessionCall<T>(
  method: string,
  path: string,
  body?: unknown,
): Promise<CallResult<T>> {
  const headers: Record<string, string> = {};
  if (body !== undefined) headers['content-type'] = 'application/json';
  const token = getSessionToken();
  if (token) headers.authorization = `Bearer ${token}`;
  try {
    const response = await fetch(`/api/eval/${path}`, {
      method,
      headers,
      body: body === undefined ? undefined : JSON.stringify(body),
      cache: 'no-store',
    });
    const payload = (await response.json().catch(() => ({}))) as T & ApiErrorBody;
    if (!response.ok) return { ok: false, status: response.status, error: payload };
    return { ok: true, data: payload, status: response.status };
  } catch (error) {
    return {
      ok: false,
      status: 0,
      error: {
        error: 'network',
        message: error instanceof Error ? error.message : 'request failed',
      },
    };
  }
}

/** Who is calling, or null when there is no usable session. */
export async function fetchMe(): Promise<Me | null> {
  if (!getSessionToken()) return null;
  const result = await sessionCall<Me>('GET', 'v1/auth/me');
  if (!result.ok) {
    if (result.status === 401 || result.status === 403) setSessionToken(null);
    return null;
  }
  return result.data;
}

/** `undefined` while loading, `null` when logged out, else the identity. */
export function useMe(): Me | null | undefined {
  const [me, setMe] = useState<Me | null | undefined>(undefined);
  useEffect(() => {
    let live = true;
    void fetchMe().then((value) => {
      if (live) setMe(value);
    });
    return () => {
      live = false;
    };
  }, []);
  return me;
}

export function errorText(error: ApiErrorBody): string {
  if (error.issues?.length) {
    return error.issues.map((issue) => `${issue.path}: ${issue.message}`).join('; ');
  }
  return error.message ?? error.error ?? 'request failed';
}
