import type { MathFinding, RenderJob, RenderStage, SceneConfig, SourceMapEntry, TimeRange, ValidationIssue } from './types';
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
  /** Why the renderer refused the last request for this scene, and what was asked for. */
  refused?: { identity: SceneRevisionIdentity; issues: ValidationIssue[]; still: boolean; quality?: SceneConfig['quality']; range?: TimeRange };
  /** Composition (scene + audio mix + backend) the job rendered; absent for jobs picked from history. */
  renderComposition?: SceneRevisionIdentity;
  /** The output of the whole scene, kept while a video of only a part of it is shown. */
  whole?: Pick<SceneOutput, 'job' | 'renderIdentity' | 'renderComposition'>;
};

/** Puts a new job in place. A part of the scene never replaces the output of the whole scene; it only covers it. */
export function withJob(output: SceneOutput, job: RenderJob, renderIdentity: SceneRevisionIdentity, renderComposition?: SceneRevisionIdentity): SceneOutput {
  const shown = output.job;
  const whole = !job.renderRange ? undefined
    : shown && !shown.renderRange ? { job: shown, renderIdentity: output.renderIdentity, renderComposition: output.renderComposition } : output.whole;
  return { ...output, job, renderIdentity, renderComposition, whole };
}

/** Back from a part to the output of the whole scene, if there is one. */
export function withoutPart(output: SceneOutput): SceneOutput {
  if (!output.job?.renderRange) return output;
  return { ...output, job: null, renderIdentity: undefined, renderComposition: undefined, ...output.whole, whole: undefined };
}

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
