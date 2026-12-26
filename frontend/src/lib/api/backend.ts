import { cookies } from 'next/headers';
import { PROJECT_COOKIE, scopedApiPath } from './projectScope';

export function backendBaseUrl(): string {
  return (
    process.env.RI_API_BACKEND_URL ??
    process.env.NEXT_PUBLIC_API_BASE_URL ??
    'http://127.0.0.1:8000'
  ).replace(/\/+$/, '');
}

export async function backendFetch(path: string, init: RequestInit = {}): Promise<Response> {
  const jar = await cookies();
  const scopedPath = scopedApiPath(path, jar.get(PROJECT_COOKIE)?.value);
  return fetch(backendBaseUrl() + scopedPath, {
    ...init,
    cache: 'no-store',
    signal: init.signal ?? AbortSignal.timeout(125_000),
  });
}
