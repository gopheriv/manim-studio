import { describe, expect, it } from 'vitest';
import { compositionRevision, createSceneContentSelector, proposalBaseIdentity, proposalRecoveryRevision, resolveHistoricalSceneIdentity, sceneRevision, sameSceneRevision } from './sceneRevision';
import type { AudioClip, ProjectGraph, SceneConfig } from './types';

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

const layoutGraph: ProjectGraph = { schemaVersion: '1.0.0', nodes: [
  { id: 'n', componentId: 'geometry.circle', parameters: { radius: 1, position: { x: 2, y: 3 } }, position: { x: 0, y: 0 } },
], edges: [] };
const renderScene: SceneConfig = { background: '#101722', quality: 'preview', frameRate: 30, frameWidth: 14.222, frameHeight: 8 };

describe('scene output revision identity', () => {
  it('ignores canvas position only: parameters named position, wire handles/order, and settings still matter', () => {
    const move = { ...layoutGraph, nodes: [{ ...layoutGraph.nodes[0], position: { x: 190, y: 42 } }] };
    const contentMove = { ...move, nodes: [{ ...move.nodes[0], parameters: { radius: 1, position: { x: 20, y: 3 } } }] };
    const wired = { ...move, edges: [{ id: 'e', source: 'n', target: 'm', sourceHandle: 'out', targetHandle: 'in' }] };
    const ids = (g: ProjectGraph) => [sceneRevision('p', 's', g, [], renderScene), compositionRevision('p', 's', g, [], renderScene, [clip], 'cairo')];
    expect(ids(move)).toEqual(ids(layoutGraph));
    for (const g of [contentMove, wired]) {
      expect(ids(g)[0]).not.toBe(ids(layoutGraph)[0]);
      expect(ids(g)[1]).not.toBe(ids(layoutGraph)[1]);
    }
    expect(ids({ ...wired, edges: [{ ...wired.edges[0], sourceHandle: 'other' }] })).not.toEqual(ids(wired));
    const select = createSceneContentSelector();
    const before = select(layoutGraph);
    expect(select(move)).toBe(before);
    expect(before.nodes[0]).not.toHaveProperty('position');
    expect(select(contentMove)).not.toBe(before);
    expect(move.nodes[0].position.x).toBe(190);
    expect(proposalBaseIdentity({ projectId: 'p', sceneId: 's', revision: ids(move)[0] }, move))
      .not.toEqual(proposalBaseIdentity({ projectId: 'p', sceneId: 's', revision: ids(layoutGraph)[0] }, layoutGraph));
    // Derived from the previous shipped normalization. Old active proposal records still reconnect after an upgrade.
    expect(proposalRecoveryRevision('p', 's', layoutGraph, [], renderScene)).toBe('cb1dbd944c8a70e8');
    expect(proposalRecoveryRevision('p', 's', move, [], renderScene)).not.toBe('cb1dbd944c8a70e8');
  });

  it('maps only an exact legacy historical digest, keeping scope, alternate quality, and the manifest intact', () => {
    const current = { projectId: 'p', sceneId: 's', revision: sceneRevision('p', 's', layoutGraph, [], renderScene) };
    const other = { ...current, revision: sceneRevision('p', 's', layoutGraph, [], { ...renderScene, quality: 'production' }) };
    const preview = { ...current, revision: '03b7ccb12f2a4c3d' };
    const production = { ...current, revision: 'f6f4623c030f2190' };
    const check = (id: typeof current, g = layoutGraph) => resolveHistoricalSceneIdentity(id, current, other, g, [], renderScene);
    expect(check(preview)).toBe(current);
    expect(check(production)).toBe(other);
    expect(preview.revision).toBe('03b7ccb12f2a4c3d');
    const foreign = { ...preview, projectId: 'foreign' };
    expect(check(foreign)).toBe(foreign);
    const wrongScene = { ...preview, sceneId: 'other' };
    expect(check(wrongScene)).toBe(wrongScene);
    expect(check(preview, { ...layoutGraph, nodes: [{ ...layoutGraph.nodes[0], parameters: { radius: 22 } }] })).toBe(preview);
    expect(check(preview, { ...layoutGraph, nodes: [{ ...layoutGraph.nodes[0], position: { x: 1, y: 0 } }] })).toBe(preview);
    expect(check(current)).toBe(current);
  });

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
