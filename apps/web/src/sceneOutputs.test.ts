import { describe, expect, it } from 'vitest';
import { sceneOutputKey, updateSceneOutputMap, withJob, withoutPart } from './sceneOutputs';
import type { RenderJob } from './types';
import { sceneRevision } from './sceneRevision';

const identity = (projectId: string, sceneId: string, expression: string) => ({
  projectId,
  sceneId,
  revision: sceneRevision(projectId, sceneId, { expression }, [], {}),
});

describe('project and scene output isolation', () => {
  it('keeps compiled Python and renders attached to only their producing scene', () => {
    const a = identity('project-a', 'scene-a', 'x**2');
    const b = identity('project-b', 'scene-b', 'x**2+1');
    const outputs = updateSceneOutputMap({}, a, (previous) => ({
      ...previous,
      compiledCode: 'class ProjectAScene(Scene): ...',
      compiledIdentity: a,
      renderIdentity: a,
      job: { id: 'render-a', status: 'running', createdAt: '', updatedAt: '', projectId: 'project-a', sceneId: 'scene-a', revision: a.revision },
    }));

    expect(outputs[sceneOutputKey(a)].compiledCode).toContain('ProjectAScene');
    expect(outputs[sceneOutputKey(a)].job?.id).toBe('render-a');
    expect(outputs[sceneOutputKey(b)]).toBeUndefined();
  });

  it('updates the producing scene after a background job completes without changing the open scene', () => {
    const a = identity('project-a', 'scene-a', 'x**2');
    const b = identity('project-b', 'scene-b', 'x**2+1');
    const outputs = updateSceneOutputMap({
      [sceneOutputKey(a)]: { renderIdentity: a, job: { id: 'render-a', status: 'running', createdAt: '', updatedAt: '', projectId: 'project-a', sceneId: 'scene-a', revision: a.revision } },
      [sceneOutputKey(b)]: { compiledCode: 'class ProjectBScene(Scene): ...', compiledIdentity: b },
    }, a, (previous) => ({ ...previous, job: { ...previous.job!, status: 'succeeded' } }));

    expect(outputs[sceneOutputKey(a)].job?.status).toBe('succeeded');
    expect(outputs[sceneOutputKey(b)].compiledCode).toContain('ProjectBScene');
    expect(outputs[sceneOutputKey(b)].job).toBeUndefined();
  });

  it('covers the whole scene with a part and gives it back', () => {
    const a = identity('project-a', 'scene-a', 'x**2');
    const later = identity('project-a', 'scene-a', 'x**3');
    const job = (id: string, renderRange?: RenderJob['renderRange']): RenderJob => ({ id, status: 'succeeded', createdAt: '', updatedAt: '', renderRange });
    const whole = withJob({ compiledCode: 'x' }, job('whole'), a, a);
    const first = withJob(whole, job('first', { start: 5, end: 10 }), later, later);
    const second = withJob(first, job('second', { start: 1, end: 2 }), later);
    expect(second.job?.id).toBe('second');
    expect(withoutPart(second)).toMatchObject({ compiledCode: 'x', job: { id: 'whole' }, renderIdentity: a, renderComposition: a, whole: undefined });
    expect(withoutPart(withJob({}, job('only', { start: 1, end: 2 }), a))).toMatchObject({ job: null, renderIdentity: undefined });
    expect(withoutPart(whole)).toBe(whole);
    expect(withJob(second, job('new whole'), later).whole).toBeUndefined();
  });
});
