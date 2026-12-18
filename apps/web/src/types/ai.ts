import type { ComponentDefinition, MathFinding, ProjectDocument, ProjectGraph, SceneConfig, SceneDocument, TimelineEvent } from './graph';
import type { RenderJob, VisualFinding, VisualReport } from './render';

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

export type PipelineVision = {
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
