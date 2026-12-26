import { NextRequest, NextResponse } from 'next/server';
import { backendBaseUrl, backendFetch } from '@/lib/api/backend';

export const dynamic = 'force-dynamic';

function rawApiSuffix(req: NextRequest): string {
  // Preserve percent-encoded characters (%252F -> %2F inside ASGI raw_path).
  const idx = req.url.indexOf('/api/');
  if (idx !== -1) {
    return req.url.slice(idx + '/api/'.length);
  }
  return req.nextUrl.pathname.replace(/^\/api\/?/, '') + req.nextUrl.search;
}

async function proxyRequest(req: NextRequest): Promise<NextResponse> {
  const path = '/api/' + rawApiSuffix(req);
  const headers = new Headers();
  const contentType = req.headers.get('content-type');
  if (contentType) headers.set('content-type', contentType);
  const accept = req.headers.get('accept');
  if (accept) headers.set('accept', accept);
  const bypass = req.headers.get('x-ri-cache-bypass');
  if (bypass) headers.set('x-ri-cache-bypass', bypass);

  const init: RequestInit = {
    method: req.method,
    headers,
    cache: 'no-store',
  };

  if (req.method !== 'GET' && req.method !== 'HEAD') {
    const bodyText = await req.text();
    if (bodyText.length > 0) {
      init.body = bodyText;
    }
  }

  try {
    const upstream = await backendFetch(path, init);
    const body = await upstream.arrayBuffer();
    const outHeaders: Record<string, string> = {
      'content-type': upstream.headers.get('content-type') ?? 'application/json',
      'cache-control': 'no-store',
    };
    const disposition = upstream.headers.get('content-disposition');
    if (disposition) outHeaders['content-disposition'] = disposition;
    const nosniff = upstream.headers.get('x-content-type-options');
    if (nosniff) outHeaders['x-content-type-options'] = nosniff;

    return new NextResponse(body, {
      status: upstream.status,
      headers: outHeaders,
    });
  } catch (err) {
    const msg = err instanceof Error ? err.message : String(err);
    return NextResponse.json(
      { detail: `RI backend unreachable at ${backendBaseUrl()}: ${msg}` },
      { status: 502 },
    );
  }
}

export async function GET(req: NextRequest): Promise<NextResponse> {
  return proxyRequest(req);
}

export async function POST(req: NextRequest): Promise<NextResponse> {
  return proxyRequest(req);
}
