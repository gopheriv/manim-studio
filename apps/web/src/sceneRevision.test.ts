import { describe, expect, it } from 'vitest';
import { compositionRevision, sceneRevision, sameSceneRevision } from './sceneRevision';
import type { AudioClip } from './types';

const graph = { nodes: [{ id: 'curve', componentId: 'geometry.function_graph', parameters: { expression: 'x**2' } }], edges: [] };
const timeline = [{ id: 'draw', nodeId: 'curve', start: 0, duration: 2 }];
const scene = { background: '#101722', quality: 'preview', frameRate: 30 };
const clip: AudioClip = {
  id: 'vo-1',
  label: 'Intro',
  kind: 'voiceover',
  assetId: 'asset-1',
  start: 0,
  trimStart: 0,
  duration: 2.5,
  volume: 1,
  fadeIn: 0,
  fadeOut: 0,
  muted: false,
  captionText: 'Watch the parabola shift.',
};

describe('scene output revision identity', () => {
  it('is stable for identical inputs and includes project, scene, graph, timeline and render settings', () => {
    const baseline = sceneRevision('project-a', 'scene-a', graph, timeline, scene);
    expect(sceneRevision('project-a', 'scene-a', graph, timeline, scene)).toBe(baseline);
    expect(sceneRevision('project-b', 'scene-a', graph, timeline, scene)).not.toBe(baseline);
    expect(sceneRevision('project-a', 'scene-b', graph, timeline, scene)).not.toBe(baseline);
    expect(sceneRevision('project-a', 'scene-a', { ...graph, nodes: [{ ...graph.nodes[0], parameters: { expression: 'x**2+2' } }] }, timeline, scene)).not.toBe(baseline);
    expect(sceneRevision('project-a', 'scene-a', graph, [{ ...timeline[0], duration: 3 }], scene)).not.toBe(baseline);
    expect(sceneRevision('project-a', 'scene-a', graph, timeline, { ...scene, quality: 'production' })).not.toBe(baseline);
  });

  it('compares a compiled or rendered output against the open scene revision', () => {
    const identity = { projectId: 'project-a', sceneId: 'scene-a', revision: sceneRevision('project-a', 'scene-a', graph, timeline, scene) };
    expect(sameSceneRevision(identity, identity)).toBe(true);
    expect(sameSceneRevision(identity, { ...identity, sceneId: 'scene-b' })).toBe(false);
  });

  it('changes compositionRevision when narration, volume, timing, mute state or renderer backend changes', () => {
    const baseline = compositionRevision('project-a', 'scene-a', graph, timeline, scene, [clip], 'cairo');
    expect(compositionRevision('project-a', 'scene-a', graph, timeline, scene, [clip], 'cairo')).toBe(baseline);
    expect(compositionRevision('project-a', 'scene-a', graph, timeline, scene, [], 'cairo')).not.toBe(baseline);
    expect(compositionRevision('project-a', 'scene-a', graph, timeline, scene, [{ ...clip, volume: 0.5 }], 'cairo')).not.toBe(baseline);
    expect(compositionRevision('project-a', 'scene-a', graph, timeline, scene, [{ ...clip, start: 0.5 }], 'cairo')).not.toBe(baseline);
    expect(compositionRevision('project-a', 'scene-a', graph, timeline, scene, [{ ...clip, muted: true }], 'cairo')).not.toBe(baseline);
    expect(compositionRevision('project-a', 'scene-a', graph, timeline, scene, [{ ...clip, captionText: 'Updated.' }], 'cairo')).not.toBe(baseline);
    expect(compositionRevision('project-a', 'scene-a', graph, timeline, scene, [clip], 'opengl')).not.toBe(baseline);
    // Graph revision itself remains unaffected by audio/backend changes.
    expect(sceneRevision('project-a', 'scene-a', graph, timeline, scene)).not.toBe(baseline);
  });
});
