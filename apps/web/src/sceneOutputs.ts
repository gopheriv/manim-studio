import type { MathFinding, RenderJob, RenderStage, SourceMapEntry, ValidationIssue } from './types';
import type { SceneRevisionIdentity } from './sceneRevision';

export type SceneOutput = {
  compiledCode?: string;
  sourceMap?: SourceMapEntry[];
  compileIssues?: ValidationIssue[];
  mathFindings?: MathFinding[];
  mathIdentity?: SceneRevisionIdentity;
  compiledIdentity?: SceneRevisionIdentity;
  job?: RenderJob | null;
  renderIdentity?: SceneRevisionIdentity;
  /** Composition (scene + audio mix + backend) the job rendered; absent for jobs picked from history. */
  renderComposition?: SceneRevisionIdentity;
};

export type SceneOutputMap = Record<string, SceneOutput>;

const renderStageLabels: Record<RenderStage, string> = {
  queued: 'Render queued', preparing: 'Preparing render', running: 'Rendering scene',
  encoding: 'Encoding MP4', verifying: 'Verifying MP4', completed: 'Render complete',
  failed: 'Render failed', cancelled: 'Render cancelled',
};

export function renderStageLabel(job: RenderJob): string {
  return renderStageLabels[job.stage ?? (job.status === 'succeeded' ? 'completed' : job.status)];
}

export function sceneOutputKey(identity: Pick<SceneRevisionIdentity, 'projectId' | 'sceneId'>): string {
  return `${identity.projectId}::${identity.sceneId}`;
}

export function updateSceneOutputMap(
  outputs: SceneOutputMap,
  identity: Pick<SceneRevisionIdentity, 'projectId' | 'sceneId'>,
  update: (previous: SceneOutput) => SceneOutput,
): SceneOutputMap {
  const key = sceneOutputKey(identity);
  const previous = outputs[key] ?? {};
  const next = update(previous);
  return next === previous ? outputs : { ...outputs, [key]: next };
}
