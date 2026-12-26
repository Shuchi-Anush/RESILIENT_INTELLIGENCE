import { NextRequest, NextResponse } from 'next/server';

export function proxy(request: NextRequest): NextResponse {
  const host = request.headers.get('host')?.toLowerCase() ?? '';
  const origin = request.headers.get('origin');
  const protocol = request.nextUrl.protocol;
  const local = /^(?:localhost|127\.0\.0\.1|\[::1\])(?::\d{1,5})?$/.test(host);
  if (!local || request.headers.get('sec-fetch-site') === 'cross-site' ||
      (origin !== null && origin.toLowerCase() !== protocol + '//' + host)) {
    return NextResponse.json({ detail: 'Use the local RI application origin' }, { status: 403 });
  }
  return NextResponse.next();
}

export const config = { matcher: '/api/:path*' };
