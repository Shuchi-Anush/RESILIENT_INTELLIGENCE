import { NextResponse } from 'next/server';
import {
  BridgeHttpError,
  generateCodeGraphForBoundCorpus,
  getCodeGraphSummary,
} from '@/lib/code-graph/graphifyBridge';

export const dynamic = 'force-dynamic';

export async function GET(): Promise<NextResponse> {
  try {
    const summary = await getCodeGraphSummary();
    return NextResponse.json(summary);
  } catch (err) {
    const detail = err instanceof Error ? err.message : String(err);
    const status = err instanceof BridgeHttpError ? Math.max(err.status, 400) : 502;
    return NextResponse.json(
      {
        status: 'error',
        corpus_root: null,
        presentation_dir: null,
        node_count: 0,
        edge_count: 0,
        community_count: 0,
        communities: [],
        report_markdown: null,
        external_audit: {
          raw_html_exists: false,
          offline_html_exists: false,
          is_raw_html_self_contained: false,
          external_script_urls: [],
          pinned_sri_hashes: [],
          note: detail,
        },
        message: detail,
      },
      { status },
    );
  }
}

export async function POST(): Promise<NextResponse> {
  try {
    const summary = await generateCodeGraphForBoundCorpus();
    return NextResponse.json(summary);
  } catch (err) {
    const detail = err instanceof Error ? err.message : String(err);
    const status = err instanceof BridgeHttpError ? err.status : 500;
    return NextResponse.json({ detail }, { status });
  }
}
