// TypeScript DTOs matching backend/reports/ri-013f/openapi.json & Graphify 0.9.129 artifacts

export type EngineLifecycleStatus =
  | 'UNINITIALIZED'
  | 'ONLINE'
  | 'DEGRADED'
  | 'OFFLINE';

export type BeliefStatus = 'CURRENT' | 'STALE' | 'INVALIDATED';

export type ResearchState =
  | 'SUPPORTED_VALID'
  | 'NEEDS_REVIEW_PARTIAL'
  | 'CONTRADICTED_CONFLICT'
  | 'PROVISIONALLY_UNRESOLVED'
  | 'UNSUPPORTED_WITHDRAWN';

export type GraphifyOperation =
  | 'query'
  | 'explain'
  | 'path'
  | 'affected'
  | 'def'
  | 'callers'
  | 'callees'
  | 'chain'
  | 'importers'
  | 'tests'
  | 'outline'
  | 'god-nodes'
  | 'cycles'
  | 'section';

export type ExportFormat =
  | 'tree'
  | 'callflow-html'
  | 'wiki'
  | 'obsidian'
  | 'graphml'
  | 'offline-canvas'
  | 'offline-html'
  | 'cypher'
  | 'svg';

export interface SupportRecordDto {
  source_file?: string;
  source_location?: string;
  confidence_tier?: string;
  confidence_score?: number;
  upstream_origin?: string;
  origin?: string;
  context?: string;
  [key: string]: unknown;
}

export interface StatusResponseDto {
  status: EngineLifecycleStatus | string;
  db_path: string;
  degraded: boolean;
  degraded_reason: string;
  last_system_time: string | null;
  total_beliefs: number;
  total_assertions: number;
  stats: Record<string, number>;
  corpus_id: string | null;
  corpus_root: string | null;
  extractor_version: string | null;
  contract_version: string | null;
  derived_error: string | null;
  derived_pending: boolean;
  cache_backend?: string;
}

export interface AssertionModelDto {
  evidence_id: string;
  subject_id: string;
  label: string;
  source_file: string;
  kind: 'component' | 'concept' | 'dependency' | string;
  predicate: string;
  object_id: string;
  object_label: string;
  subject_kind: string;
  object_kind: string;
  source_locations: string[];
  confidence_tier: string;
  upstream_origin: string;
  confidence_calibrated: boolean;
  context: string;
  support_records: SupportRecordDto[];
}

export interface BeliefModelDto {
  belief_id: string;
  description: string;
  confidence: number;
  evidence_ids: string[];
  valid_from: string;
  valid_to: string | null;
  system_from: string;
  system_to: string | null;
  status: BeliefStatus | string;
  parent_belief_ids: string[];
  pending_revalidation?: boolean;
}

export interface BeliefDetailResponseDto {
  belief: BeliefModelDto;
  supporting_assertions: AssertionModelDto[];
  parent_beliefs: BeliefModelDto[];
  downstream_beliefs: BeliefModelDto[];
  history: Record<string, unknown>[];
  explanation: string;
}

export interface DerivedBeliefViewDto {
  belief_id: string;
  pending_revalidation: boolean;
  rule_id: string;
  research_state: ResearchState | string;
  storage_status: BeliefStatus | string;
  confidence: number;
  conflict_flag: boolean;
  evidence_ids: string[];
  active_supports: string[];
  parent_belief_ids: string[];
  explanation: string;
  version: number;
}

export interface DerivedBeliefDetailDto extends DerivedBeliefViewDto {
  params: Record<string, unknown>;
}

export interface RegisterDerivedRuleRequestDto {
  belief_id: string;
  rule_id: string;
  params: Record<string, unknown>;
  evidence_ids: string[];
  parent_belief_ids: string[];
}

export interface RegisterDerivedRuleResponseDto {
  registered: string;
  rule_id: string;
  derived_belief_count: number;
}

export interface EvalTimingsMsDto {
  source_extract_ms: number | null;
  canonicalize_ms: number | null;
  diff_ms: number | null;
  impact_select_ms: number | null;
  reval_ms: number | null;
  persistence_ms: number | null;
  end_to_end_ms: number | null;
}

export interface EvalMetricsDto {
  eligible_existing_count: number;
  selected_existing_count: number;
  evals_existing_targeted: number;
  evals_existing_full: number;
  newly_derived_count: number;
  reference_affected_count: number;
  changed_outcome_count: number;
  avoided_count: number;
  affected_set_precision: number | null;
  affected_set_recall: number | null;
  empty_set_detection_accuracy: number | null;
  avoided_existing_pct: number | null;
  stale_belief_rate: number;
  unaffected_belief_invariance: number;
  targeted_vs_full_parity: boolean;
  timings_ms: EvalTimingsMsDto;
}

export interface DerivedMetricsUnavailableDto {
  message: string;
  pending_revalidation?: boolean;
  error?: string | null;
}

export interface DerivedSummaryDto {
  affected_count: number;
  newly_created_count: number;
  avoided_count: number;
  total_derived: number;
  affected_ids: string[];
  newly_created_ids: string[];
}

export interface DerivedReconcileResponseDto {
  base: {
    changed_file: string;
    total_beliefs: number;
    revalidated_count: number;
    invalidated_count: number;
    added_count: number;
    avoided_count: number;
  };
  derived: DerivedSummaryDto;
  metrics: EvalMetricsDto;
}

export interface DependencyGraphNodeDto {
  id: string;
  label: string;
  full_id: string;
  type: 'belief' | 'evidence' | string;
  status?: string;
  pending_revalidation?: boolean;
  confidence?: number;
  description?: string;
  kind?: string;
  predicate?: string;
  file?: string;
  subject_id?: string | null;
  subject_label?: string | null;
  object_id?: string | null;
  object_label?: string | null;
  object_kind?: string | null;
  source_location?: string | null;
  source_locations?: string[];
  confidence_tier?: string | null;
  confidence_calibrated?: boolean | null;
  upstream_origin?: string | null;
  support_records?: SupportRecordDto[];
  support_count?: number;
  support_record_count?: number;
  distinct_source_count?: number;
  rule_id?: string | null;
  research_state?: string | null;
  active_support_count?: number;
  declared_support_count?: number;
  valid_from?: string | null;
  valid_to?: string | null;
  system_from?: string | null;
  system_to?: string | null;
}

export interface DependencyGraphEdgeDto {
  id?: string;
  source: string;
  target: string;
  type: 'derives' | 'supports' | string;
}

export interface DependencyGraphResponseDto {
  nodes: DependencyGraphNodeDto[];
  edges: DependencyGraphEdgeDto[];
}

export interface DependencySummaryDto {
  revision: string;
  corpus_id: string | null;
  snapshot_hash: string | null;
  snapshot_sequence: number | null;
  node_count: number;
  edge_count: number;
  belief_count: number;
  evidence_count: number;
  unavailable_dependency_count: number;
  derived_pending: boolean;
  derived_error: string | null;
}

export interface DependencyInventoryDto {
  revision: string;
  nodes: DependencyGraphNodeDto[];
  total: number;
  next_offset: number | null;
}

export interface DependencyLineageDto extends DependencyGraphResponseDto {
  revision: string;
  root_id: string;
  truncated: boolean;
  limits_reached: ('depth' | 'nodes' | 'edges')[];
}

export interface DependencyAdjacentDto extends DependencyGraphResponseDto {
  revision: string;
  root_id: string;
  total: number;
  next_offset: number | null;
}

export interface BootstrapRequestDto {
  codebase_path?: string | null;
  valid_time?: string | null;
  valid_to?: string | null;
}

export interface BootstrapResponseDto {
  message: string;
  codebase_path: string | null;
  corpus_id: string | null;
  extractor_version?: string | null;
  contract_version?: string | null;
  assertion_count: number;
  belief_count: number;
  derived_belief_count?: number;
  system_time: string | null;
}

export interface ReconcileRequestDto {
  changed_file?: string | null;
  codebase_path?: string | null;
  valid_time?: string | null;
  valid_to?: string | null;
  new_assertions?: AssertionModelDto[] | null;
  scenario?: string | null;
}

export interface ExplanationItemDto {
  belief_id: string;
  disposition: string;
  reason: string;
  evidence_id: string | null;
}

export interface ReconcileResponseDto {
  changed_file: string;
  total_beliefs: number;
  revalidated_count: number;
  invalidated_count: number;
  added_count: number;
  avoided_count: number;
  avoided_ratio: number;
  affected_belief_ids: string[];
  unaffected_belief_ids: string[];
  explanations: ExplanationItemDto[];
  system_time: string | null;
  human_narrative: string;
  provenance_updated_count: number;
  corpus_id: string | null;
  derived?: DerivedReconcileResponseDto | null;
  pipeline_timings_ms?: Record<string, number | null> | null;
}

// ── RI-013F Backend Graphify Capabilities, Architecture, Query & Exports ──────

export interface SnapshotIdentityDto {
  corpus_id: string;
  snapshot_hash: string;
  snapshot_sequence: number;
  graph_sha256: string;
  representation: 'raw' | 'clustered';
  graphify_version: string;
}

export interface DocumentIdentityDto {
  source_file: string;
  sha256: string;
}

export interface ExportCapabilityDto {
  format: ExportFormat | string;
  available: boolean;
  reason: string | null;
}

export interface CapabilitiesDto {
  graphify_version: string;
  corpus_bound: boolean;
  operations: GraphifyOperation[];
  exports: ExportCapabilityDto[];
  incremental_preview: string;
}

export interface ArchitectureCommunityDto {
  id: number;
  label: string;
  hub_label: string;
  member_count: number;
  cohesion: number;
}

export interface ArchitectureDto {
  snapshot: SnapshotIdentityDto;
  nodes: number;
  edges: number;
  directed: boolean;
  node_types: Record<string, number>;
  relationships: Record<string, number>;
  communities: ArchitectureCommunityDto[];
  members: string[];
  highly_connected: Array<{ id?: string; label?: string; degree?: number; [key: string]: unknown }>;
  surprising_connections: Array<{
    source?: string;
    target?: string;
    source_files?: string[];
    confidence?: string;
    relation?: string;
    why?: string;
    [key: string]: unknown;
  }>;
}

export interface QueryRequestDto {
  operation: GraphifyOperation;
  name?: string | null;
  target?: string | null;
  file?: string | null;
  depth?: number;
  traversal?: 'bfs' | 'dfs';
  direction?: 'directed' | 'undirected';
  limit?: number;
}

export interface ProjectDto {
  id: string;
  name: string;
  path: string;
  indexed: boolean;
  operation: ProjectOperationDto | null;
}

export interface ProjectOperationDto {
  id: string;
  kind: 'index' | 'refresh';
  state: 'queued' | 'running' | 'succeeded' | 'failed' | 'cancelled' | 'interrupted';
  stage: string;
  error: string | null;
  result: {
    bootstrap?: BootstrapResponseDto;
    reconciliation?: ReconcileResponseDto;
    presentation?: Record<string, string>;
  } | null;
  created_at: string;
  updated_at: string;
}

export interface ProjectsResponseDto {
  projects: ProjectDto[];
  import_enabled: boolean;
}

export interface ProjectSourcesDto {
  files: Array<{ path: string; bytes: number; kind?: 'code' | 'document' }>;
  total: number;
  offset: number;
  limit: number;
}

export interface ProjectSourceDto {
  path: string;
  total_lines: number;
  sha256: string;
  view: 'working_tree';
  lines: Array<{ number: number; text: string }>;
}

export interface ProjectChangesDto {
  added: string[];
  modified: string[];
  removed: string[];
}

export interface ProjectIntegrationsDto {
  ri_agent?: ProjectIntegrationsDto["mcp"] | null;
  graphify_version: string;
  mcp: {
    available: boolean;
    reason: string | null;
    command: string | null;
    args: string[];
    cwd: string | null;
    env: Record<string, string>;
    snapshot: SnapshotIdentityDto | null;
  };
}

export interface QueryResultDto {
  snapshot: SnapshotIdentityDto;
  operation: GraphifyOperation | string;
  outcome: 'ok' | 'ambiguous' | 'not_found' | 'no_path';
  native_exit_code: number;
  text: string;
  truncated: boolean;
  document?: DocumentIdentityDto | null;
}

export interface ExportArtifactDto {
  snapshot: SnapshotIdentityDto;
  format: ExportFormat | string;
  state: 'ready' | string;
  filename: string;
  url: string;
  sha256: string;
  bytes: number;
  generated_at: string;
  external_browser_assets: boolean;
}

export interface PreviewDifferenceDto {
  incremental_only: number;
  forced_only: number;
  semantic: number;
  provenance: number;
}

export interface IncrementalPreviewDto {
  phase: 'verified_preview' | 'mismatch';
  equivalent: boolean;
  corpus_id: string;
  base_snapshot_sequence: number;
  base_snapshot_hash: string;
  candidate_snapshot_hash: string;
  raw_graph_sha256: string;
  normalized_graph_sha256: string;
  forced_graph_sha256: string;
  native_seconds: number;
  forced_seconds: number;
  native_ast_cache_hits: number | null;
  forced_ast_cache_hits: number | null;
  differences: PreviewDifferenceDto;
  artifact_id: string;
}

// ── Code Graph Summary & Preserved Directional Inspection DTOs ────────────────

export interface CodeGraphCommunityDto {
  community_id: number;
  node_count: number;
  sample_labels: string[];
  label?: string;
  hub_label?: string;
  cohesion?: number;
}

export interface CodeGraphExternalAuditDto {
  raw_html_exists: boolean;
  offline_html_exists: boolean;
  native_offline_html_exists?: boolean;
  is_raw_html_self_contained: boolean;
  external_script_urls: string[];
  pinned_sri_hashes: string[];
  note: string;
}

export interface CodeGraphSummaryDto {
  status: 'available' | 'stale' | 'not_generated' | 'uninitialized' | 'error';
  corpus_root: string | null;
  presentation_dir: string | null;
  node_count: number;
  edge_count: number;
  community_count: number;
  communities: CodeGraphCommunityDto[];
  report_markdown: string | null;
  external_audit: CodeGraphExternalAuditDto;
  message?: string;
  error_code?: string | null;
}

export interface CodeGraphQueryNodeDto {
  id: string;
  label: string;
  source_file: string;
  source_location?: string;
  file_type: string;
  community: number | null;
  degree: number;
}

export interface CodeGraphDirectedEdgeDto {
  source: string;
  target: string;
  relation: string;
  confidence: string;
  source_file?: string;
  source_location?: string;
  context?: string;
}

export interface CodeGraphQueryResponseDto {
  mode: 'search' | 'node' | 'bfs' | 'dfs' | 'path' | 'affected';
  query: string;
  nodes: CodeGraphQueryNodeDto[];
  edges: CodeGraphDirectedEdgeDto[];
  path_ids?: string[];
  native_text?: string;
  native_outcome?: QueryResultDto['outcome'];
  snapshot?: SnapshotIdentityDto;
  affected_hits?: Array<{
    node_id: string;
    label: string;
    source_file: string;
    depth: number;
    via_relation: string;
    via_file: string | null;
    via_location: string | null;
  }>;
  note?: string;
}

// ── RI-016A/B Ask RI, Wiki, Git & Diff, MCP Health, Native Preview & P1 Workflows ──

export type AnswerProvider = 'structural' | 'ollama';
export type AnswerJobState = 'queued' | 'running' | 'complete' | 'cancelled' | 'failed';
export type AnswerOutcome = 'evidence' | 'unknown' | 'insufficient_evidence' | 'stale_snapshot';

export interface InstalledModelDto {
  name: string;
  size_bytes: number;
  size_gib: number;
  family: string;
  parameter_size: string;
  quantization_level: string;
  role: 'chat_code' | 'multimodal_vision' | 'embedding';
  selectable: boolean;
  note: string;
}

export interface AnswerCapabilitiesDto {
  providers: AnswerProvider[];
  ollama_configured: boolean;
  ollama_available: boolean;
  model: string | null;
  reason: string | null;
  installed_models?: InstalledModelDto[];
  native_mcp_available?: boolean;
  routing_modes?: string[];
}

export interface AnswerCitationDto {
  id: string;
  path: string;
  line: number;
  sha256: string;
  excerpt: string;
  excerpt_truncated: boolean;
}

export interface AnswerFactDto {
  id: string;
  text: string;
  citation: AnswerCitationDto;
}

export interface AnswerDto {
  outcome: AnswerOutcome;
  provider: AnswerProvider;
  requested_provider: AnswerProvider;
  message: string;
  facts: AnswerFactDto[];
  snapshot: SnapshotIdentityDto | null;
  fallback_reason: string | null;
  routed_strategy?: string;
  matched_operations?: string[];
  vocab_tokens?: string[];
  structural_summary?: string | null;
  explanation?: string | null;
  explanation_non_authoritative?: boolean;
  model_used?: string | null;
}

export interface AnswerJobDto {
  id: string;
  state: AnswerJobState;
  result: AnswerDto | null;
  error: string | null;
}

export interface WikiEntryDto {
  path: string;
  title: string;
  bytes: number;
  excerpt: string;
}

export interface WikiSearchDto {
  snapshot: SnapshotIdentityDto;
  artifact_sha256: string;
  total: number;
  offset: number;
  limit: number;
  pages: WikiEntryDto[];
}

export interface MarkdownPageDto {
  snapshot: SnapshotIdentityDto;
  artifact_sha256: string;
  content_sha256: string;
  path: string;
  title: string;
  markdown: string;
  start_line: number;
  end_line: number;
  total_lines: number;
  next_line: number | null;
  truncated_lines: boolean;
}

export interface GitStatusDto {
  state: 'available' | 'not_repository' | 'unavailable' | 'unsupported';
  reason: string | null;
  subdirectory: string | null;
  branch: string | null;
  head: string | null;
  detached: boolean;
  unborn: boolean;
}

export interface ChangeImpactDto {
  snapshot: SnapshotIdentityDto;
  files: Array<{
    path: string;
    change: 'added' | 'modified' | 'removed';
    in_committed_graph: boolean;
  }>;
  changed_file_count: number;
  matched_file_count: number;
  nodes_in_changed_files: number;
  communities: number[];
  community_count: number;
  truncated: boolean;
}

export interface ChangeDiffDto {
  path: string;
  change: 'added' | 'modified' | 'removed' | 'unchanged';
  managed_sha256: string | null;
  origin_sha256: string | null;
  added_lines: number;
  removed_lines: number;
  truncated: boolean;
  diff_lines: string[];
}

export interface McpHealthDto {
  state: 'ready' | 'unavailable' | 'busy' | 'stale' | 'timeout' | 'error';
  reason: string | null;
  snapshot: SnapshotIdentityDto | null;
  server: string | null;
  tools: string[];
  graph_stats: string | Record<string, unknown> | null;
}

export interface NativePreviewCapabilitiesDto {
  sql: boolean;
  terraform: boolean;
  manifest?: boolean;
  mcp_config?: boolean;
  scip?: boolean;
  pdf?: boolean;
}

export interface NativeFilePreviewDto {
  representation: 'native_file_preview';
  source_path: string;
  source_sha256: string;
  language: 'sql' | 'terraform' | 'manifest' | 'mcp_config' | 'scip' | 'pdf';
  nodes: Array<Record<string, unknown>>;
  edges: Array<Record<string, unknown>>;
  text_preview?: string | null;
  note?: string | null;
}

export interface WorkMemoryRecordDto {
  path: string;
  type: string;
  date: string;
  question: string;
  outcome: string;
  correction: string;
  source_nodes: string[];
  source_snapshot_hash: string | null;
  historical: boolean;
}

export interface WorkMemoryStateDto {
  snapshot: SnapshotIdentityDto;
  memory_count: number;
  records: WorkMemoryRecordDto[];
  preferred: Array<Record<string, unknown>>;
  tentative: Array<Record<string, unknown>>;
  contested: Array<Record<string, unknown>>;
  dead_ends: Array<Record<string, unknown>>;
  corrections: Array<Record<string, unknown>>;
  learning_overlay: Record<string, unknown>;
  lessons_markdown: string;
  non_authoritative_note: string;
}

export interface MergePreviewResponseDto {
  authoritative: false;
  representation: 'exploratory_cross_repo_preview';
  caveat: string;
  projects: Array<{
    project_id: string;
    project_name: string;
    snapshot_sequence: number;
    graph_sha256: string;
    node_count: number;
    edge_count: number;
  }>;
  merged_nodes: number;
  merged_edges: number;
  shared_external_symbols: string[];
  cross_repo_calls: number;
  cross_repo_call_samples: Array<{
    source_project: string;
    target_project: string;
    source_label: string;
    target_label: string;
    relation: string;
  }>;
}

export interface WatchStatusDto {
  project_id: string;
  enabled: boolean;
  auto_reconcile: boolean;
  debounce_seconds: number;
  state: 'stopped' | 'watching' | 'debouncing' | 'refreshing' | 'error';
  pending_changes: ProjectChangesDto;
  last_checked_at: string | null;
  last_triggered_operation_id: string | null;
  last_error: string | null;
  caveat: string;
}

export interface TreeNodeDataDto {
  name: string;
  total_count: number;
  children: TreeNodeDataDto[];
  symbol?: { source_file: string; source_location: string; id: string } | null;
}

export interface NativeTreeDto {
  snapshot: SnapshotIdentityDto;
  project_label: string;
  total_nodes: number;
  total_edges: number;
  root: TreeNodeDataDto;
  symbol_locations: Record<string, Array<{ source_file: string; source_location: string; id: string }>>;
}

export interface CallflowDiagramNodeDto {
  id: string;
  label: string;
  source_file: string;
  source_location: string;
  kind: string;
  degree: number;
}

export interface CallflowDiagramEdgeDto {
  source: string;
  target: string;
  relation: string;
  confidence: string;
  weight: number;
}

export interface CallflowRowDto {
  node_id: string;
  label: string;
  source_file: string;
  source_location: string;
  kind: string;
  callers: string[];
  callees: string[];
}

export interface CallflowSectionDto {
  id: string;
  name: string;
  communities: string[];
  node_count: number;
  edge_count: number;
  keywords: string[];
  key_files: Array<{ path: string; nodes: number }>;
  diagram_nodes: CallflowDiagramNodeDto[];
  diagram_edges: CallflowDiagramEdgeDto[];
  call_rows: CallflowRowDto[];
  mermaid: string;
}

export interface CallflowOverviewEdgeDto {
  source_section: string;
  target_section: string;
  count: number;
  top_relation: string;
}

export interface NativeCallflowDto {
  snapshot: SnapshotIdentityDto;
  project_name: string;
  total_nodes: number;
  total_edges: number;
  community_count: number;
  flow_chain: string;
  overview_mermaid: string;
  overview_edges: CallflowOverviewEdgeDto[];
  sections: CallflowSectionDto[];
}

// ── RI-PRODUCT-CLOSURE-001 Snapshot-Bound Research Receipts v1 ────────────────

export interface BeliefAccountingDto {
  assertions: number;
  latest_base_beliefs: number;
  latest_derived_beliefs: number;
  latest_system_beliefs: number;
  latest_base_by_status: Record<string, number>;
  latest_derived_by_status: Record<string, number>;
  prior_system_revisions: number;
  materialized_rule_outcomes: number;
  derived_outcomes: Record<string, number>;
  registered_rule_specs: number;
}

export interface ComparatorReceiptComparisonDto {
  full_comparator_executed: boolean;
  eligible_existing: number;
  selected_existing_candidates: number;
  targeted_existing_evaluations: number;
  full_existing_evaluations: number | null;
  reference_affected_existing: number | null;
  reference_unaffected_existing: number | null;
  changed_existing: number;
  invalidated_existing: number;
  added_derived: number;
  avoided_existing_evaluations: number | null;
  avoided_existing_pct: number | null;
  targeted_vs_full_parity: boolean | null;
  timings_ms: EvalTimingsMsDto;
}

export interface ComparatorReceiptDto {
  receipt_version: number;
  operation_id: string;
  recorded_at: string;
  snapshot: {
    corpus_id: string;
    snapshot_hash: string;
    snapshot_sequence: number;
    graphify_version: string;
  };
  previous_snapshot: {
    snapshot_sequence: number | null;
    snapshot_hash: string | null;
  };
  derived_state_sha256: string;
  source_changed: boolean;
  base_reconciliation: {
    changed_file: string;
    total_beliefs: number;
    revalidated_count: number;
    invalidated_count: number;
    added_count: number;
    avoided_count: number;
  };
  comparison: ComparatorReceiptComparisonDto;
}

export type ResearchReceiptStatus = 'current' | 'historical' | 'unavailable';

export interface ProjectResearchResponseDto {
  version: number;
  project_id: string;
  snapshot: SnapshotIdentityDto | null;
  freshness: 'current' | 'changed' | 'stale' | string;
  accounting: BeliefAccountingDto;
  receipt_status: ResearchReceiptStatus;
  receipt: ComparatorReceiptDto | null;
  session_telemetry_available: boolean;
}
