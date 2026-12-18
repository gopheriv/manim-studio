import type { ValidationIssue } from './graph';

export type RenderStage = 'queued' | 'preparing' | 'running' | 'encoding' | 'verifying' | 'completed' | 'failed' | 'cancelled';

export type RenderBackend = 'cairo' | 'opengl';

export type RendererCapabilities = {
  cairo: boolean;
  opengl: boolean;
  nvenc: boolean;
  gpuName?: string | null;
  colabCli?: boolean;
};

export type RemoteRendererConfigSummary = {
  url: string | null;
  name: string | null;
  tokenFile: string | null;
  hasToken: boolean;
};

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
  latex?: boolean | null;
  backends?: RendererCapabilities | null;
  defaultBackend?: RenderBackend;
  configurable?: boolean;
  colabCliAvailable?: boolean;
  remoteConfig?: RemoteRendererConfigSummary | null;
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
  hasAudio?: boolean;
  subtitlesUrl?: string | null;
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
