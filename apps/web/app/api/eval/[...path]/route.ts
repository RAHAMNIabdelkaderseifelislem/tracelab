/**
 * The wizard's only door to the API.
 *
 * Writes need a project key, and a browser must never hold one: any script on the
 * page, any extension, any copy-pasted curl in a screenshot would leak it. So the
 * key stays on the server (`TRACELAB_API_KEY`) and this route proxies the handful of
 * calls the wizard needs, passing the caller's JSON through unchanged.
 *
 * Two behaviours worth knowing:
 *
 * - **Unknown paths are refused**, not forwarded. A blanket proxy would let a page
 *   reach `DELETE /v1/datasets/...` by accident, and the allow-list is the cheapest
 *   place to have an opinion about that.
 * - **The upstream's status and body are passed through**, so the wizard can show
 *   the real `400 confirmation_required` message instead of "something went wrong".
 */
import { NextResponse } from 'next/server';

const API_URL = (
  process.env.TRACELAB_API_URL ??
  process.env.NEXT_PUBLIC_TRACELAB_API_URL ??
  ''
).replace(/\/+$/, '');
const API_KEY = process.env.TRACELAB_API_KEY ?? '';

/**
 * `GET`/`POST` targets, restricted to what the wizard actually calls.
 *
 * Deliberately **not** proxied (backend-only in v0.3.0): the split, duplicate,
 * promote, lineage and metric-version endpoints. The wizard calls none of them, and
 * an allow-list entry with no caller is a door with no handle on the inside — it only
 * widens what a compromised page could reach. When the wizard grows a step that needs
 * one, add the pattern here in the same commit that adds the caller.
 */
const GET_PATHS = [
  /^v1\/metrics$/,
  /^v1\/targets$/,
  /^v1\/targets\/[^/]+$/,
  /^v1\/datasets$/,
  /^v1\/runs\/[^/]+$/,
  /^v1\/runs\/[^/]+\/cases$/,
  // Judge calibration reads (v0.5.0 stage E): the run page labels cases and
  // summarises agreement; both are scoped to one run by construction.
  /^v1\/runs\/[^/]+\/labels$/,
  /^v1\/runs\/[^/]+\/calibration$/,
  // Failure diagnosis reads (v0.6.0): the run page's diagnosis panel refetches
  // after its actions; scoped to one run by construction.
  /^v1\/runs\/[^/]+\/diagnosis$/,
  /^v1\/runs\/[^/]+\/cases\/[^/]+\/diagnosis$/,
];
const PUT_PATHS = [/^v1\/runs\/[^/]+\/cases\/[^/]+\/labels\/[^/]+$/];

const POST_PATHS = [
  /^v1\/targets$/,
  /^v1\/targets\/[^/]+\/probe$/,
  /^v1\/datasets$/,
  /^v1\/runs$/,
  /^v1\/runs\/[^/]+\/cancel$/,
  // Diagnosis actions (v0.6.0): snapshot a run's diagnoses, attribute one
  // case with the model, replay one case. One run/case each, by construction.
  /^v1\/runs\/[^/]+\/diagnosis$/,
  /^v1\/runs\/[^/]+\/cases\/[^/]+\/diagnose$/,
  /^v1\/runs\/[^/]+\/cases\/[^/]+\/replay$/,
];

function allowed(method: string, path: string): boolean {
  const patterns =
    method === 'GET'
      ? GET_PATHS
      : method === 'POST'
        ? POST_PATHS
        : method === 'PUT'
          ? PUT_PATHS
          : [];
  return patterns.some((pattern) => pattern.test(path));
}

export async function GET(
  request: Request,
  context: { params: Promise<{ path: string[] }> },
): Promise<NextResponse> {
  return proxy('GET', request, context);
}

export async function POST(
  request: Request,
  context: { params: Promise<{ path: string[] }> },
): Promise<NextResponse> {
  return proxy('POST', request, context);
}

export async function PUT(
  request: Request,
  context: { params: Promise<{ path: string[] }> },
): Promise<NextResponse> {
  return proxy('PUT', request, context);
}

async function proxy(
  method: 'GET' | 'POST' | 'PUT',
  request: Request,
  context: { params: Promise<{ path: string[] }> },
): Promise<NextResponse> {
  const { path } = await context.params;
  const suffix = path.join('/');
  if (!allowed(method, suffix)) {
    return NextResponse.json(
      { error: 'not_proxied', message: `the dashboard does not proxy ${method} /${suffix}` },
      { status: 400 },
    );
  }
  if (!API_URL) {
    // The demo deployment has no API. Answer with the same shape a refusal has, so
    // the wizard can explain itself instead of failing to parse.
    return NextResponse.json(
      {
        error: 'api_not_configured',
        message: 'TRACELAB_API_URL is not set on this deployment, so the wizard cannot write.',
      },
      { status: 503 },
    );
  }

  const url = new URL(request.url);
  const target = `${API_URL}/${suffix}${url.search}`;
  const headers: Record<string, string> = { accept: 'application/json' };
  if (API_KEY) headers.authorization = `Bearer ${API_KEY}`;

  let body: string | undefined;
  if (method === 'POST' || method === 'PUT') {
    headers['content-type'] = 'application/json';
    body = await request.text();
  }

  try {
    const upstream = await fetch(target, {
      method,
      headers,
      body,
      cache: 'no-store',
      signal: AbortSignal.timeout(15_000),
    });
    const text = await upstream.text();
    return new NextResponse(text, {
      status: upstream.status,
      headers: { 'content-type': upstream.headers.get('content-type') ?? 'application/json' },
    });
  } catch (error) {
    return NextResponse.json(
      {
        error: 'upstream_unreachable',
        message: error instanceof Error ? error.message : 'the API did not answer',
      },
      { status: 502 },
    );
  }
}
