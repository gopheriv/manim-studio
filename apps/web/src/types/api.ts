import type { GraphProposalReview } from './ai';
import type { AudioClip, AudioClipKind, MathFinding, ProjectAsset, ProjectGraph, SceneConfig, SceneRequirements, SourceMapEntry, TimelineEvent, ValidationIssue } from './graph';
import type { BackendChoice, FormulaEngine, RendererCapabilities, RenderJob, VisualReport } from './render';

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
  requirements?: SceneRequirements | null;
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

export type RendererConfigUpdateRequest = {
  queueMode: 'local' | 'remote';
  defaultBackend: BackendChoice;
  defaultFormulas?: FormulaEngine;
  url?: string | null;
  name?: string | null;
  token?: string | null;
  tokenFile?: string | null;
};

export type RendererConnectionTestRequest = {
  url: string;
  name?: string | null;
  token?: string | null;
  tokenFile?: string | null;
};

export type RendererConnectionTestResponse = {
  online: boolean;
  available: boolean;
  compatible: boolean | null;
  name: string | null;
  host: string | null;
  manimCE: string | null;
  sandbox: 'container' | 'process' | null;
  latex: boolean | null;
  backends: RendererCapabilities | null;
  detail: string | null;
};

export type AudioProbe = {
  duration: number;
  sampleRate?: number | null;
  channels?: number | null;
  codec?: string | null;
  peaks: number[];
};

export type AudioCapabilities = {
  disabledReason?: string;
  ffmpegAvailable: boolean;
  defaultProvider: 'openai' | 'local' | null;
  providers: {
    openai: {
      available: boolean;
      voices: string[];
      model: string;
    };
    local: {
      available: boolean;
      engine: string | null;
      voices: string[];
    };
  };
};

export type TtsSynthesizeRequest = {
  text: string;
  label?: string | null;
  start?: number;
  provider?: 'auto' | 'openai' | 'local';
  voice?: string | null;
  speed?: number;
  volume?: number;
  kind?: AudioClipKind;
};

export type TtsSynthesizeResponse = {
  asset: ProjectAsset;
  probe: AudioProbe;
  clip: AudioClip;
  provider: string;
};
