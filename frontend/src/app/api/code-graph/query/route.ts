import { NextRequest, NextResponse } from 'next/server';
import { BridgeHttpError, runCodeGraphQuery } from '@/lib/code-graph/graphifyBridge';

export const dynamic = 'force-dynamic';

const ALLOWED_MODES = new Set(['search', 'node', 'bfs', 'dfs', 'path', 'affected']);
const MAX_QUERY_LEN = 512;

export async function GET(req: NextRequest): Promise<NextResponse> {
  const sp = req.nextUrl.searchParams;
  const mode = sp.get('mode') ?? 'search';
  const q = sp.get('q') ?? '';
  const target = sp.get('target') ?? '';
  const depthRaw = Number(sp.get('depth') ?? '2');
  const depth = Number.isFinite(depthRaw) ? Math.max(1, Math.min(Math.trunc(depthRaw), 6)) : 2;

  if (!ALLOWED_MODES.has(mode)) {
    return NextResponse.json({ detail: `Unsupported query mode: ${mode}` }, { status: 400 });
  }
  if (!q.trim()) {
    return NextResponse.json({ detail: 'Query parameter q is required' }, { status: 400 });
  }
  if (q.length > MAX_QUERY_LEN || target.length > MAX_QUERY_LEN) {
    return NextResponse.json({ detail: `Query parameters exceed max length (${MAX_QUERY_LEN})` }, { status: 400 });
  }

  try {
    const result = await runCodeGraphQuery({ mode, q, target, depth });
    return NextResponse.json(result);
  } catch (err) {
    const detail = err instanceof Error ? err.message : String(err);
    const status = err instanceof BridgeHttpError ? err.status : 500;
    return NextResponse.json({ detail }, { status });
  }
}
