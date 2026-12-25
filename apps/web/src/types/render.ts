import type { ValidationIssue } from './graph';

export type RenderStage = 'queued' | 'preparing' | 'running' | 'encoding' | 'verifying' | 'completed' | 'failed' | 'cancelled';

export type RenderBackend = 'cairo' | 'opengl';

/** `auto` draws 3D scenes on a graphics card that was tested, and everything else with Cairo. */
export type BackendChoice = RenderBackend | 'auto';

/** Seconds of the timeline. */
export type TimeRange = { start: number; end: number };

/** Who typesets formulas: a LaTeX installation, or the studio's own typesetter. */
export type FormulaEngine = 'latex' | 'builtin';

export type RendererCapabilities = {
  cairo: boolean;
  /** The graphics card drew a test image. */
  opengl: boolean;
  openglDetail?: string | null;
  glRenderer?: string | null;
  glVersion?: string | null;
  verifiedBackends?: RenderBackend[];
  /** The ways this renderer can set formulas. */
  formulas?: FormulaEngine[];
  nvenc: boolean;
  tex?: boolean;
  ffmpeg?: boolean;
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
  defaultBackend?: BackendChoice;
  defaultFormulas?: FormulaEngine;
  configurable?: boolean;
  colabCliAvailable?: boolean;
  remoteConfig?: RemoteRendererConfigSummary | null;
};

export type RenderProgress = {
  percent: number | null;
  completedAnimations: number;
  /** Null when the number depends on values that are only known while rendering. */
  totalAnimations: number | null;
  currentLabel?: string | null;
  currentNodeId?: string | null;
  etaSeconds?: number | null;
  framesPerSecond?: number | null;
  cacheReusedAnimations?: number;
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
  progress?: RenderProgress | null;
  /** What was not drawn again: the whole video, or its picture under a new sound or caption track. */
  reused?: 'composition' | 'visual' | null;
  rendererBackend?: RenderBackend | null;
  formulas?: FormulaEngine | null;
  /** The seconds of the scene this video shows, when it does not show all of it. */
  renderRange?: TimeRange | null;
  /** The longest that Manim may draw before the render is stopped. */
  limitSeconds?: number | null;
  /** The computer that renders it, when it is not this one. */
  rendererName?: string | null;
  /** Only for the preview of an AI proposal, which has a fixed time. */
  budgetSeconds?: number | null;
  budgetDeadline?: string | null;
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
