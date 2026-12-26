import assert from 'node:assert/strict';
import test from 'node:test';
import { resolveDerivedDisplayStatus } from '../src/components/ui/derivedStatusDisplay';
import { graphLayout } from '../src/features/dependencies/graphLayout';
import { readProjectId, scopedApiPath } from '../src/lib/api/projectScope';
import {
  ApiError,
  encodePathId,
  fetchBeliefDetail,
  postProjectQuestion,
  postRegisterDerivedRule,
} from '../src/lib/api/client';
import {
  buildProjectStarters,
  decodeReadableText,
  describeDerivedRule,
  extractSourceCitations,
  formatApiErrorMessage,
  formatBytes,
  formatReadableEvidence,
  formatRiTerm,
  formatTemporalField,
  formatTimestampLocal,
  humanizeBeliefText,
  isCallableHubLabel,
  normalizeGraphifyEdgeDirection,
  parseSourceLineNumber,
  shortSymbol,
} from '../src/lib/utils/identifiers';

test('F3 derived status display enforces pending precedence over cached CURRENT', () => {
  const storagePending = resolveDerivedDisplayStatus('storage', 'CURRENT', true);
  assert.equal(storagePending.effectiveBadge, 'STALE');
  assert.equal(storagePending.priorLabel, 'Prior stored: CURRENT');

  const researchPending = resolveDerivedDisplayStatus('research', 'SUPPORTED_VALID', true);
  assert.equal(researchPending.effectiveBadge, 'PENDING');
  assert.equal(researchPending.priorLabel, 'Prior state: SUPPORTED_VALID');

  const settled = resolveDerivedDisplayStatus('storage', 'CURRENT', false);
  assert.equal(settled.effectiveBadge, 'CURRENT');
  assert.equal(settled.priorLabel, null);
});

test('readable evidence formatting and Graphify _src/_tgt direction preservation', () => {
  assert.equal(
    shortSymbol('component:auth_validator_verify_token:exists@auth%2Fvalidator.py'),
    'auth_validator_verify_token:exists',
  );
  const readable = formatReadableEvidence({
    subject_id: 'ingest_parser_parse_alert',
    label: 'parse_alert()',
    predicate: 'calls',
    object_id: 'auth_validator_verify_token',
    object_label: 'verify_token()',
    source_file: 'ingest/parser.py',
  });
  assert.equal(readable.readableTitle, 'parse_alert() calls verify_token()');

  const directed = normalizeGraphifyEdgeDirection({
    source: 'b_node',
    target: 'a_node',
    _src: 'a_node',
    _tgt: 'b_node',
    relation: 'calls',
    confidence: 'EXTRACTED',
  });
  assert.equal(directed.source, 'a_node');
  assert.equal(directed.target, 'b_node');
  assert.equal(directed.relation, 'calls');
});

test('temporal formatting preserves Unknown start without inventing timestamps', () => {
  assert.equal(formatTemporalField('', 'start'), 'Unknown start');
  assert.equal(formatTemporalField(null, 'start'), 'Unknown start');
  assert.equal(formatTemporalField(null, 'end'), 'Present (open interval)');
  assert.equal(formatTemporalField('2026-10-01T00:00:00Z', 'start'), '2026-10-01T00:00:00Z');
  assert.equal(formatBytes(2048), '2.0 KiB');
});

test('encodePathId keeps %2F literal path encoding and handles 422/409 ApiError details', async () => {
  assert.equal(
    encodePathId('component:auth_validator:exists@auth%2Fvalidator.py'),
    'component%3Aauth_validator%3Aexists%40auth%252Fvalidator.py',
  );

  const originalFetch = globalThis.fetch;
  try {
    let seenUrl = '';
    globalThis.fetch = (async (input: RequestInfo | URL) => {
      seenUrl = String(input);
      return new Response(
        JSON.stringify({
          detail: [{ loc: ['body', 'rule_id'], msg: 'Unknown rule_id', type: 'value_error' }],
        }),
        { status: 422, headers: { 'content-type': 'application/json' } },
      );
    }) as typeof fetch;

    await assert.rejects(
      () =>
        postRegisterDerivedRule({
          belief_id: 'derived:x',
          rule_id: 'BAD_RULE',
          params: {},
          evidence_ids: [],
          parent_belief_ids: [],
        }),
      (err: unknown) => {
        assert.ok(err instanceof ApiError);
        assert.equal(err.status, 422);
        assert.equal(err.validationIssues.length, 1);
        assert.match(err.detail, /body\.rule_id: Unknown rule_id/);
        return true;
      },
    );
    assert.equal(seenUrl, '/api/derived/register');

    globalThis.fetch = (async (input: RequestInfo | URL) => {
      seenUrl = String(input);
      return new Response(
        JSON.stringify({ detail: { code: 'source_changed', message: 'Reconcile source changes first' } }),
        { status: 409, headers: { 'content-type': 'application/json' } },
      );
    }) as typeof fetch;

    await assert.rejects(
      () => fetchBeliefDetail('component:a%2Fb@a%2Fb.py'),
      (err: unknown) => {
        assert.ok(err instanceof ApiError);
        assert.equal(err.status, 409);
        assert.equal(err.errorCode, 'source_changed');
        assert.equal(err.detail, 'Reconcile source changes first');
        return true;
      },
    );
    assert.equal(seenUrl, '/api/beliefs/component%3Aa%252Fb%40a%252Fb.py');
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test('managed project routing scopes legacy API calls and preserves raw identifiers', () => {
  const id = '02fde04cab54';
  const detail = '/api/beliefs/component%3Aauth%40src%252Fservice.py';
  assert.equal(readProjectId(id), id);
  assert.equal(scopedApiPath(detail, id), '/api/projects/' + id + '/workspace' + detail);
  assert.equal(scopedApiPath('/api/projects', id), '/api/projects');
  const inventory = '/api/projects/' + id + '/sources?prefix=src%2FAPI';
  assert.equal(scopedApiPath(inventory, id), inventory);
  assert.equal(readProjectId('../unknown'), undefined);
  assert.equal(scopedApiPath(detail, '../unknown'), detail);
});

test('graphLayout handles empty, hierarchical, and cyclic DAG graphs cleanly', () => {
  assert.deepEqual(graphLayout([], []), []);
  const pos = graphLayout(
    [
      { id: 'e1', label: 'e1', full_id: 'e1', type: 'evidence' },
      { id: 'b1', label: 'b1', full_id: 'b1', type: 'belief' },
      { id: 'd1', label: 'd1', full_id: 'd1', type: 'belief' },
    ],
    [
      { source: 'e1', target: 'b1', type: 'supports' },
      { source: 'b1', target: 'd1', type: 'derives' },
    ],
  );
  const byId = new Map(pos.map((p) => [p.id, p]));
  assert.ok((byId.get('e1')?.y ?? -1) < (byId.get('b1')?.y ?? -1));
  assert.ok((byId.get('b1')?.y ?? -1) < (byId.get('d1')?.y ?? -1));

  // Cycle tolerance without infinite recursion
  const cyc = graphLayout(
    [
      { id: 'x', label: 'x', full_id: 'x', type: 'belief' },
      { id: 'y', label: 'y', full_id: 'y', type: 'belief' },
    ],
    [
      { source: 'x', target: 'y', type: 'derives' },
      { source: 'y', target: 'x', type: 'derives' },
    ],
  );
  assert.equal(cyc.length, 2);

  // Row wrapping keeps sibling horizontal coordinates bounded even above 6 nodes
  const siblings = Array.from({ length: 14 }, (_, idx) => ({
    id: `s${idx}`,
    label: `s${idx}`,
    full_id: `s${idx}`,
    type: 'evidence' as const,
  }));
  const wrapped = graphLayout(
    [...siblings, { id: 'leaf', label: 'leaf', full_id: 'leaf', type: 'belief' as const }],
    siblings.map((s) => ({ source: s.id, target: 'leaf', type: 'supports' as const })),
  );
  const maxX = Math.max(...wrapped.map((p) => p.x));
  const leafPos = wrapped.find((p) => p.id === 'leaf');
  const maxSiblingY = Math.max(...wrapped.filter((p) => p.id !== 'leaf').map((p) => p.y));
  assert.ok(maxX < 1200, `Expected wrapped layout width < 1200, got ${maxX}`);
  assert.ok((leafPos?.y ?? -1) > maxSiblingY, 'Derived child layer must sit strictly below wrapped parent rows');
});

test('extractSourceCitations and parseSourceLineNumber identify safe relative source links', () => {
  assert.equal(parseSourceLineNumber('L42-L58'), 42);
  assert.equal(parseSourceLineNumber('line 17'), 17);
  assert.equal(parseSourceLineNumber(undefined), 1);

  const raw =
    'Graph: graph.json (567 nodes)\n' +
    'Def compute_identity (ri/live_pipeline.py:214)\n' +
    'Caller: ingest/parser.py line 19\n' +
    'Ignore traversal ../secret.py:5 and absolute /etc/passwd.py:1\n';
  const citations = extractSourceCitations(raw);
  assert.deepEqual(citations, [
    { path: 'ri/live_pipeline.py', line: 214, label: 'ri/live_pipeline.py:214' },
    { path: 'ingest/parser.py', line: 19, label: 'ingest/parser.py:19' },
  ]);
});

test('describeDerivedRule explains deterministic rules clearly without fabricated certainty', () => {
  const r1 = describeDerivedRule('R1_MULTI_EVIDENCE_COUPLING', { min_outbound: 3 });
  assert.match(r1.title, /Multi-Evidence/i);
  assert.match(r1.semantics, /3 distinct dependency assertions/i);
  assert.match(r1.semantics, /share one source file/i);
  const direct = describeDerivedRule('DIRECT_EXACT');
  assert.match(direct.title, /Direct Exact/i);
});

test('postProjectQuestion forwards explicit local Ollama model selection only when set', async () => {
  const originalFetch = globalThis.fetch;
  const bodies: string[] = [];
  try {
    globalThis.fetch = (async (_input: RequestInfo | URL, init?: RequestInit) => {
      bodies.push(String(init?.body ?? ''));
      return new Response(
        JSON.stringify({ id: 'job1', state: 'queued', result: null, error: null }),
        { status: 202, headers: { 'content-type': 'application/json' } },
      );
    }) as typeof fetch;

    await postProjectQuestion('abc123def456', 'Where is foo defined?', 'structural');
    await postProjectQuestion('abc123def456', 'Explain pricing flow', 'ollama', 'gemma3:4b');
    await postProjectQuestion('abc123def456', 'Explain pricing flow', 'ollama', '   ');

    assert.deepEqual(JSON.parse(bodies[0] ?? '{}'), { question: 'Where is foo defined?', provider: 'structural' });
    assert.deepEqual(JSON.parse(bodies[1] ?? '{}'), { question: 'Explain pricing flow', provider: 'ollama', model: 'gemma3:4b' });
    assert.deepEqual(JSON.parse(bodies[2] ?? '{}'), { question: 'Explain pricing flow', provider: 'ollama' });
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test('RI closure helpers format timestamps, friendly 409 errors, terminology, and project starters', () => {
  const ts = formatTimestampLocal('2026-12-25T14:34:22.711071+00:00');
  assert.equal(ts.valid, true);
  assert.equal(ts.utc, '2026-12-25 14:34:22 UTC');
  assert.ok(ts.local.length > 0);
  assert.equal(formatTimestampLocal(null).local, 'Not recorded');

  const staleErr = formatApiErrorMessage(409, 'Source changed', 'source_changed');
  assert.match(staleErr.summary, /Repository changed — refresh required/);
  assert.match(staleErr.technical, /HTTP 409 · source_changed/);

  assert.equal(formatRiTerm('God Nodes in Graphify Output'), 'Architectural Hubs in Architecture Report');
  assert.equal(formatRiTerm('Auto-generated by graphify'), 'Generated from committed repository structure');
  assert.equal(formatRiTerm('*Generated by [graphify](https://github.com/Graphify-Labs/graphify)*'), '*Generated by Resilient Intelligence from the indexed snapshot*');
  assert.equal(formatRiTerm('Part of the graphify knowledge wiki.'), 'Part of the Resilient Intelligence repository wiki.');
  assert.equal(formatRiTerm('run `graphify query` to explore isolated nodes.'), 'use Ask RI or Explore → Queries (14) to inspect isolated nodes.');
  assert.equal(formatRiTerm('# Graph Report - graphify-presentation'), '# Architecture Report');
  assert.equal(formatRiTerm('GraphifyAdapter stays intact'), 'GraphifyAdapter stays intact');

  const starters = buildProjectStarters({
    hubs: [{ label: 'compute_score()' }, { label: 'load_events' }],
    sampleModule: 'scoring.py',
  });
  assert.ok(starters.length >= 4);
  assert.equal(starters[0]?.supportedBy, 'def');
  assert.ok(starters.some((s) => s.prompt.includes('Which functions call compute_score?')));

  assert.equal(isCallableHubLabel('compute_score()'), true);
  assert.equal(isCallableHubLabel('PolicyVerdict'), false);
  const classStarters = buildProjectStarters({
    hubs: [{ label: 'PolicyVerdict' }, { label: 'evaluate_event()' }],
  });
  assert.ok(!classStarters.some((s) => /Which functions call PolicyVerdict|What does PolicyVerdict call/i.test(s.prompt)));
  assert.ok(classStarters.some((s) => s.prompt === 'Where is PolicyVerdict defined?'));
  assert.ok(classStarters.some((s) => s.prompt === 'Explain how PolicyVerdict works'));
});

test('decodeReadableText, humanizeBeliefText, and offline heuristic wording normalization', () => {
  assert.equal(
    decodeReadableText('component:server:exists@api%2Fserver.py and src%2Fcore%2Fengine.py'),
    'component:server:exists@api/server.py and src/core/engine.py',
  );
  assert.equal(decodeReadableText(null), '');
  assert.equal(
    humanizeBeliefText("Component 'server.py' exists in api%2Fserver.py", 'fallback'),
    'server.py exists in api/server.py',
  );
  assert.equal(
    humanizeBeliefText("PolicyVerdict handles escalation anchored by 'component:pv@api%2Fpolicy.py'"),
    'PolicyVerdict handles escalation.',
  );
  assert.equal(
    humanizeBeliefText("Subject 'api_server' maintains active multi-evidence dependency coupling across 8 distinct dependency assertion(s) in 1 source file(s), anchored by 'api_server:exists@api%2Fserver.py'."),
    "Subject 'api_server' maintains active multi-evidence dependency coupling across 8 distinct dependency assertion(s) in 1 source file(s).",
  );
  assert.equal(
    humanizeBeliefText('', 'component:verify_token@auth%2Fvalidator.py'),
    'verify_token',
  );
  assert.equal(
    formatRiTerm('Contains 12 model-reasoned connections that need verification.'),
    'Contains 12 heuristic cross-file links extracted structurally (verify in source; no local LLM required).',
  );
});
