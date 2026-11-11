import type { RenderJob } from './types';
import type { ValidationIssue } from './types';
import type { SceneRevisionIdentity } from './sceneRevision';

export type SceneOutput = {
  compiledCode?: string;
  compileIssues?: ValidationIssue[];
  compiledIdentity?: SceneRevisionIdentity;
  job?: RenderJob | null;
  renderIdentity?: SceneRevisionIdentity;
};

export type SceneOutputMap = Record<string, SceneOutput>;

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
