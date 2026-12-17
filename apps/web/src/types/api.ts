import type { GraphProposalReview } from './ai';
import type { MathFinding, ProjectGraph, SceneConfig, SourceMapEntry, TimelineEvent, ValidationIssue } from './graph';
import type { RenderJob, VisualReport } from './render';

export type EditorSceneRequest = {
  graph: ProjectGraph;
  timeline: TimelineEvent[];
  scene: SceneConfig;
  projectId: string;
  sceneId: string;
};

export type HealthStatus = {
  status: string;
  databaseReady: boolean;
  manimCE: string | null;
  ffmpeg: boolean;
  latex: boolean;
  components: number;
  llmConfigured: boolean;
  semanticRetrievalConfigured: boolean;
  llmModel?: string | null;
  llmModelPreferred?: string | null;
  llmModelVerified?: boolean | null;
  reasoningEffort?: string | null;
};

export type ValidateGraphResponse = {
  valid: boolean;
  issues: ValidationIssue[];
  mathFindings: MathFinding[];
};

export type CompileGraphResponse = {
  valid: boolean;
  code?: string | null;
  issues: ValidationIssue[];
  sourceMap: SourceMapEntry[];
  mathFindings: MathFinding[];
};

export type PreviewFrameResult = {
  blob: Blob;
  durationMs: number;
  time: number;
};

export type RenderManifestResponse = {
  visualReport?: VisualReport | null;
};

export type RenderLogsResponse = {
  logs: string;
};

export type ReindexKnowledgeOptions = {
  includeUpstream?: boolean;
  maxPages?: number;
};

export type ReindexKnowledgeResponse = {
  records: number;
  components: number;
  sources: number;
  semanticEnabled: boolean;
  vectorsIndexed: number;
  upstreamVersion: string | null;
  upstreamPagesDiscovered: number;
  upstreamPagesFetched: number;
  upstreamPagesFailed: number;
  upstreamPagesSkipped: number;
};

export type ProposalRunStatus = {
  id: string;
  status: string;
  projectId: string | null;
  sceneId: string | null;
  proposal: GraphProposalReview | null;
  repairRunId: string | null;
  candidateRender: RenderJob | null;
};

export type ModelCheckResponse = {
  llmModel: string | null;
  llmModelPreferred: string | null;
  llmModelVerified: boolean | null;
  reasoningEffort: string | null;
  source: string;
  detail: string;
};
