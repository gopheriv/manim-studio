import type { Edge, Node } from '@xyflow/react';

export type PortDefinition = {
  id: string;
  label: string;
  type: string;
  required: boolean;
  multiple: boolean;
  capabilities?: string[];
  requiresCapabilities?: string[];
};

export type ParameterDefinition = {
  type: string;
  default: unknown;
  min?: number;
  max?: number;
  max_length?: number;
  options?: string[];
  [key: string]: unknown;
};

export type VisibleWhen = { parameter: string; equals: unknown[] } | { inputConnected: string; is: boolean };

/** How the editor shows one parameter. Served by the API; never part of the parameter schema. */
export type ParameterPresentation = {
  label: string;
  help: string;
  group: string;
  widget: string;
  unit?: string;
  step?: number;
  optionLabels?: Record<string, string>;
  variables?: string[];
  axisLabels?: string[];
  columnLabels?: string[];
  visibleWhen?: VisibleWhen;
};

export type PortPresentation = { typeLabel: string; accepts?: string; help?: string };

export type BlockPresentation = {
  icon: string;
  summary: string[];
  groups: string[];
  parameters: Record<string, ParameterPresentation>;
  ports: { inputs: Record<string, PortPresentation>; outputs: Record<string, PortPresentation> };
};

export type ComponentDefinition = {
  id: string;
  version: string;
  name: string;
  category: string;
  subcategory?: string;
  description: string;
  engine: string;
  kind: string;
  executionBehavior?: 'object' | 'animation' | 'control' | 'scene';
  parameters: Record<string, ParameterDefinition>;
  inputs: PortDefinition[];
  outputs: PortDefinition[];
  tags: string[];
  manimSymbols?: string[];
  supportedManimVersions?: string[];
  documentationRefs?: string[];
  presentation?: BlockPresentation;
};

export type StudioNodeData = {
  componentId: string;
  name: string;
  category: string;
  description: string;
  kind: string;
  executionBehavior?: string;
  parameters: Record<string, unknown>;
  inputs: PortDefinition[];
  outputs: PortDefinition[];
  proposalChange?: 'added' | 'modified' | 'removed';
  [key: string]: unknown;
};

export type StudioNode = Node<StudioNodeData, 'studio'>;
export type StudioEdge = Edge;

export type TimelineEvent = {
  id: string;
  nodeId: string;
  start: number;
  duration: number;
  easing?: 'linear' | 'smooth' | 'ease_in_sine' | 'ease_out_sine' | 'ease_in_out_sine';
};

export type SceneConfig = {
  background: string;
  quality: 'preview' | 'production';
  frameRate: number;
  frameWidth: number;
  frameHeight: number;
  pixelWidth?: number | null;
  pixelHeight?: number | null;
};

export type ProjectGraph = {
  schemaVersion: '1.0.0';
  nodes: Array<{
    id: string;
    componentId: string;
    parameters: Record<string, unknown>;
    position: { x: number; y: number };
  }>;
  edges: Array<{
    id: string;
    source: string;
    target: string;
    sourceHandle: string;
    targetHandle: string;
  }>;
};

export type SceneDocument = {
  id: string;
  name: string;
  graph: ProjectGraph;
  timeline: TimelineEvent[];
  rendererConfig: SceneConfig;
  createdAt: string;
  updatedAt: string;
};

export type ProjectAsset = {
  id: string;
  name: string;
  mediaType: string;
  location: string;
  sizeBytes?: number | null;
};

export type ProjectDocument = {
  schemaVersion: '1.0.0';
  id: string;
  name: string;
  graph: ProjectGraph;
  timeline: TimelineEvent[];
  scene: SceneConfig;
  scenes?: SceneDocument[];
  activeSceneId?: string | null;
  assets?: ProjectAsset[];
  sourceVersion?: string;
  createdAt: string;
  updatedAt: string;
};

export type SavedGraphComponent = {
  id: string;
  schemaVersion: '1.0.0';
  name: string;
  description: string;
  tags: string[];
  componentIds: string[];
  graph: ProjectGraph;
  timeline: TimelineEvent[];
  createdAt: string;
  updatedAt: string;
};

export type SavedGraphComponentSummary = Omit<SavedGraphComponent, 'graph' | 'timeline'>;

export type ValidationIssue = {
  code: string;
  message: string;
  nodeId?: string | null;
  edgeId?: string | null;
  portId?: string | null;
  projectId?: string | null;
  sceneId?: string | null;
  eventId?: string | null;
  relatedEventId?: string | null;
  targetId?: string | null;
  property?: string | null;
  start?: number | null;
  end?: number | null;
  resolution?: string | null;
  sourceLine?: number | null;
  operation?: string | null;
  parameters?: string[];
};

export type SourceMapEntry = {
  startLine: number;
  endLine: number;
  nodeId: string;
  projectId?: string | null;
  sceneId?: string | null;
  eventId?: string | null;
  operation: string;
  parameters: string[];
};

export type MathFinding = {
  status: 'verified' | 'disproved' | 'unknown' | 'unsupported' | 'error';
  property: string;
  expression: string;
  expected: string;
  method: string;
  assumptions: string[];
  message: string;
  counterexample?: string | null;
  nodeId?: string | null;
  sourceNodeId?: string | null;
  override: boolean;
};

export type EvaluatedScene = {
  mode: 'approximate';
  supported: boolean;
  time: number;
  duration: number;
  irDigest: string;
  frameWidth: number;
  frameHeight: number;
  background: string;
  objects: Array<{
    nodeId: string;
    paths: Array<Array<[number, number]>>;
    closed: boolean;
    position: [number, number];
    transform: [number, number, number, number, number, number];
    bounds: [number, number, number, number];
    color: string;
    fillOpacity: number;
    strokeOpacity: number;
    visible: boolean;
    framePlacement: 'hidden' | 'inside' | 'crossing' | 'outside';
  }>;
  warnings: Array<{ nodeId: string; operation: string; category: 'stateful' | 'unsupported'; message: string }>;
};

export type RenderStage = 'queued' | 'preparing' | 'running' | 'encoding' | 'verifying' | 'completed' | 'failed' | 'cancelled';

/** Whether this editor can render now. In remote mode the private renderer does the rendering. */
export type RendererStatus = {
  mode: 'local' | 'remote';
  configured: boolean;
  online: boolean;
  available: boolean;
  name: string | null;
  host?: string | null;
  detail: string | null;
  manimCE?: string | null;
  sandbox?: 'container' | 'process' | null;
  compatible?: boolean | null;
};

export type RenderJob = {
  id: string;
  status: 'queued' | 'running' | 'succeeded' | 'failed' | 'cancelled';
  stage?: RenderStage;
  attempt?: number | null;
  createdAt: string;
  updatedAt: string;
  projectId?: string | null;
  sceneId?: string | null;
  revision?: string | null;
  sceneName?: string | null;
  message?: string | null;
  artifactUrl?: string | null;
  manifestUrl?: string | null;
  visualStatus?: VisualReport['status'] | null;
  visualFindingCount?: number;
  logsUrl?: string | null;
  diagnostics?: ValidationIssue[];
};

export type VisualFinding = {
  code: 'visual.frame_edge' | 'visual.offscreen' | 'visual.possible_clipping' | 'visual.unexpected_blank'
    | 'visual.label_clipping' | 'visual.label_overlap' | 'visual.label_small' | 'visual.label_low_contrast'
    | 'visual.layout_shift' | 'visual.unexpected_scale' | 'visual.object_missing' | 'visual.object_framing';
  time: number;
  nodeId?: string | null;
  relatedNodeId?: string | null;
  evidence: 'pixels' | 'estimated_geometry' | 'pixels_and_estimate' | 'native_bounds' | 'pixels_and_native_label'
    | 'native_layout' | 'native_layout_and_estimate';
  message: string;
  resolution: string;
  boundsPx?: [number, number, number, number] | null;
  relatedBoundsPx?: [number, number, number, number] | null;
  contrastRatio?: number | null;
  backdropColor?: string | null;
  referenceTime?: number | null;
  referenceBoundsPx?: [number, number, number, number] | null;
};

export type VisualReport = {
  schemaVersion: 'm2m.visual.v1';
  status: 'complete' | 'findings' | 'partial' | 'not_run';
  irDigest?: string | null;
  samples: Array<{
    requestedTime: number; time: number; reasons: string[]; foregroundFraction: number; edges: string[];
    nativeLabelCount?: number | null; nativeLabelIds?: string[]; labelSizeIds?: string[]; labelContrastIds?: string[];
    layoutObjectIds?: string[]; measuredObjectIds?: string[]; framedObjectIds?: string[];
  }>;
  findings: VisualFinding[];
  checks: Array<{ name: string; status: 'checked' | 'findings' | 'not_run' | 'incomplete'; detail: string }>;
  omittedFindings: number;
};

export type VisionReview = {
  schemaVersion: 'm2m.vision.v1';
  jobId: string;
  irDigest: string;
  artifactSha256: string;
  provider: 'openai' | 'ollama';
  model: string;
  objective: string;
  reviewedAt: string;
  status: 'clear' | 'needs_revision' | 'inconclusive';
  frames: Array<{ id: string; time: number; reasons: string[]; sha256: string }>;
  issues: Array<{
    type: 'clipping' | 'unreadable_label' | 'overlap' | 'missing_object' | 'layout' | 'unexpected_blank' | 'objective_mismatch';
    frameId: string; time: number; nodeId: string | null; severity: 'low' | 'medium' | 'high'; description: string;
  }>;
};

export type VisionReviewState = {
  provider: VisionReview['provider'] | null; model: string | null; available: boolean; running: boolean; review: VisionReview | null;
};

export type SearchResult = {
  score: number;
  component: ComponentDefinition;
  matchedTerms: string[];
  evidence: RetrievalEvidence[];
  retrievalMode: 'bm25' | 'hybrid';
  matchKind?: 'ranked' | 'exact' | 'dependency' | 'companion';
  dependencies?: Array<{
    portId: string;
    dataType: string;
    required: boolean;
    multiple: boolean;
    requiredCapabilities: string[];
    providers: Array<{ componentId: string; portId: string }>;
  }>;
};

export type RetrievalEvidence = {
  recordId: string;
  kind: string;
  title: string;
  sourceTitle: string;
  sourceUrl: string;
  sourceVersion: string;
  retrievedAt: string | null;
  supportedManimVersions: string[];
  score: number;
  excerpt: string;
};

export type NodeExplanation = {
  componentId: string;
  explanation: string;
  parameterNotes: Array<{ parameter: string; note: string }>;
  caveats: string[];
  evidence: RetrievalEvidence[];
};

export type GeneratedGraphResponse = {
  graph: ProjectDocument['graph'];
  timeline: TimelineEvent[];
  summary: string;
  retrievedComponents: SearchResult[];
};

export type GraphRepairResponse = {
  graph: ProjectDocument['graph'];
  timeline: TimelineEvent[];
  summary: string;
};

export type GraphPatchOperation =
  | { op: 'add_node'; node: ProjectGraph['nodes'][number] }
  | { op: 'remove_node'; node_id: string }
  | { op: 'replace_node'; node: ProjectGraph['nodes'][number] }
  | { op: 'update_parameters'; node_id: string; parameters: Record<string, unknown> }
  | { op: 'connect'; edge: ProjectGraph['edges'][number]; index: number }
  | { op: 'disconnect'; edge_id: string }
  | { op: 'add_event' | 'update_timing'; event: TimelineEvent }
  | { op: 'remove_event'; event_id: string }
  | { op: 'update_scene_settings'; scene: SceneConfig };

export type GraphPatch = {
  visualCandidateJobId?: string;
  schema_version: 'm2m.patch.v1';
  base_revision: string;
  project_id: string | null;
  scene_id: string | null;
  operations: GraphPatchOperation[];
  evidence_ids: string[];
  reason: string;
};

export type GraphPatchResult = { graph: ProjectGraph; timeline: TimelineEvent[]; scene: SceneConfig; ir_digest: string; mathFindings?: MathFinding[] };
export type VisualRepairSource = {
  jobId: string; finding: VisualFinding; candidateIrDigest: string; changedNodeId: string | null; baselineFindings: VisualFinding[];
  strategy: 'label' | 'viewport'; baselineSamples: VisualReport['samples'];
};

export type GraphProposalReview = GraphPatchResult & {
  patch: GraphPatch; retrievedComponents: SearchResult[]; repairEvidence?: RetrievalEvidence[]; visualRepair?: VisualRepairSource | null;
  runId?: string;
};
export type ScenePatchRevision = {
  id: string; parent_id: string | null; base_revision: string; ir_digest: string;
  applied_at: string; patch: GraphPatch; scene: SceneDocument;
};
export type CommittedScenePatch = GraphPatchResult & { project: ProjectDocument; revision: ScenePatchRevision };

export type TwinFinding = {
  code: 'twin.offscreen' | 'twin.clipped' | 'twin.overlap' | 'twin.empty_frame' | 'twin.never_visible' | 'twin.too_small';
  severity: 'error' | 'warning';
  time: number;
  nodeId: string | null;
  relatedNodeId: string | null;
  message: string;
  resolution: string;
  bounds: [number, number, number, number] | null;
};

export type TwinReport = {
  version: 'm2m.twin.v1';
  passed: boolean;
  duration: number;
  frameWidth: number;
  frameHeight: number;
  samples: number;
  quantum: number;
  estimatedNodes: number;
  findings: TwinFinding[];
  gaps: { nodeId: string; reason: string }[];
};

export type StoryboardBeat = {
  id: string;
  title: string;
  narration: string;
  durationSeconds: number;
  objects: { id: string; role: string; description: string; componentHint: string | null; region: string }[];
  actions: { verb: string; targets: string[]; description: string }[];
  claims: { id: string | null; kind: string; statement: string }[];
};

export type ClaimOutcome = 'verified' | 'disproved' | 'unsupported' | 'skipped' | 'pending';

export type PipelineClaim = {
  id: string; kind: string; statement: string; checkNodeId: string | null; outcome: ClaimOutcome; detail: string | null;
  required?: boolean;
  presentation?: { status: 'pending' | 'unbound' | 'unscheduled' | 'not_observed' | 'observed' | 'skipped'; objectIds: string[]; time?: number; missingObjectIds?: string[] };
  /** What a check planned in the storyboard tests, e.g. "d/dx(x**2) = 2*x". */
  checkSummary?: string | null;
};

export type LessonProblem =
  | { kind: 'beat_dropped'; beatId: string; title: string; detail: string }
  | { kind: 'check_failed'; beatId: string; claimId: string | null; statement: string | null; detail: string }
  | { kind: 'claim_unverified' | 'claim_unseen'; beatId: string; claimId: string; statement: string; detail: string }
  | { kind: 'claim_plan_missing'; detail: string }
  | { kind: 'visual_review_unconfirmed'; detail: string }
  | { kind: 'preview_missing'; detail: string }
  | { kind: 'review_flagged'; source: 'vision'; nodeId: string | null; type: string; time: number | null; detail: string };

export type LessonStatus = {
  status: 'complete' | 'partial' | 'flagged';
  problems: LessonProblem[];
  claims: Record<'verified' | 'disproved' | 'unsupported' | 'skipped', number>;
  beats?: { built: number; planned: number };
  visualReview?: string;
};

export type RepairCheck = {
  source: 'visual' | 'vision'; nodeId: string | null; message: string; outcome: 'fixed' | 'remains' | 'unchecked';
  detail: string | null;
};

export type PipelineStage = 'storyboarding' | 'lowering' | 'validating' | 'simulating' | 'rendering_preview' | 'inspecting';

type PipelineVision = {
  status: string; model?: string; detail?: string;
  issues?: { type: string; nodeId: string | null; severity: string; description: string; time: number;
    attribution?: { detail: string; nodeIds: string[] }; unconfirmed?: boolean }[];
};

export type PipelineState = {
  stage: PipelineStage;
  storyboard?: { title: string; learningGoal: string; audience: string; beats: StoryboardBeat[] };
  beats: { id: string; title: string; status: 'lowering' | 'lowered' | 'failed'; summary?: string; detail?: string;
    nodeIds?: string[]; start?: number | null; end?: number | null; claims?: PipelineClaim[]; checkFailures?: string[];
    durationMs?: number }[];
  renders?: string[];
  lesson?: LessonStatus;
  repairChecks?: RepairCheck[];
  twin?: TwinReport;
  twinHistory?: { round: number; passed: boolean; errors: number }[];
  autoFixes: string[];
  repairs: { stage: string; outcome: 'applied' | 'failed'; issues: string[]; summary?: string; detail?: string }[];
  preview?: { jobId: string; status: string; attempts: { jobId: string; status: string; irDigest: string }[] };
  visual?: { status: string; findings: VisualFinding[] };
  vision?: PipelineVision;
  visionAfterRepair?: PipelineVision;
  log: { stage: string; durationMs: number; outcome: string; detail: string }[];
  error?: string;
};

export type PipelineRun = {
  id: string;
  status: string;
  mode: 'generate' | 'repair' | 'pipeline' | null;
  model: string | null;
  projectId: string | null;
  sceneId: string | null;
  proposal: GraphProposalReview | null;
  candidateRender: RenderJob | null;
  candidateRenderJobId: string | null;
  repairRunId: string | null;
  pipeline: PipelineState | null;
  failureStatus: number | null;
  modelUsage: { outputCharged: number; outputLimit: number | null; calls: number; reportedInputTokens: number; reportedOutputTokens: number } | null;
};

/** One stored MP4 that counts against the account's storage; projectId is null for deleted projects and unsaved drafts. */
export type StoredRender = {
  id: string;
  projectId: string | null;
  projectName: string | null;
  sceneName: string | null;
  quality: string;
  createdAt: string;
  sizeBytes: number;
  artifactUrl: string;
};

export type AccountStorage = {
  usedBytes: number;
  assetBytes: number;
  renderBytes: number;
  /** Null outside hosted mode, where no quota applies. */
  limitBytes: number | null;
  renders: StoredRender[];
};
