import type { SceneConfig, TimelineEvent } from './types';

export type SceneRevisionIdentity = {
  projectId: string;
  sceneId: string;
  revision: string;
};

function canonical(value: unknown): string {
  if (Array.isArray(value)) return `[${value.map(canonical).join(',')}]`;
  if (value && typeof value === 'object') {
    const entries = Object.entries(value as Record<string, unknown>)
      .filter(([, item]) => item !== undefined)
      .sort(([left], [right]) => left.localeCompare(right));
    return `{${entries.map(([key, item]) => `${JSON.stringify(key)}:${canonical(item)}`).join(',')}}`;
  }
  return JSON.stringify(value) ?? 'null';
}

function hash(value: string): string {
  let left = 0x811c9dc5;
  let right = 0x9e3779b9;
  for (let index = 0; index < value.length; index += 1) {
    const code = value.charCodeAt(index);
    left = Math.imul(left ^ code, 0x01000193) >>> 0;
    right = Math.imul(right ^ code, 0x85ebca6b) >>> 0;
  }
  return `${left.toString(16).padStart(8, '0')}${right.toString(16).padStart(8, '0')}`;
}

export function sceneRevision(projectId: string, sceneId: string, graph: unknown, timeline: unknown, scene: unknown): string {
  return hash(canonical({ projectId, sceneId, graph, timeline, scene }));
}

/**
 * Identity of everything a rendered MP4 depends on: the scene revision plus the audio mix and the render backend.
 * The graph revision (`sceneRevision`) stays the contract for compile output, AI proposals and diagnostics; this one
 * decides whether a rendered video still matches the editor, so narration, volume, clip timing or a Cairo/OpenGL
 * switch mark the output stale.
 */
export function compositionRevision(
  projectId: string,
  sceneId: string,
  graph: unknown,
  timeline: unknown,
  scene: unknown,
  audioTracks: unknown,
  rendererBackend: string,
): string {
  return hash(canonical({
    kind: 'composition',
    projectId,
    sceneId,
    graph,
    timeline,
    scene,
    audioTracks: Array.isArray(audioTracks) ? audioTracks : [],
    rendererBackend,
  }));
}

export function proposalRecoveryRevision(projectId: string, sceneId: string, graph: unknown, timeline: TimelineEvent[], scene: SceneConfig): string {
  const normalizedTimeline = timeline.map((event) => ({ ...event, easing: event.easing ?? 'linear' }));
  const normalizedScene = { ...scene, pixelWidth: scene.pixelWidth ?? null, pixelHeight: scene.pixelHeight ?? null };
  return sceneRevision(projectId, sceneId, graph, normalizedTimeline, normalizedScene);
}

export function sameSceneRevision(left: SceneRevisionIdentity | null | undefined, right: SceneRevisionIdentity | null | undefined): boolean {
  return Boolean(left && right
    && left.projectId === right.projectId
    && left.sceneId === right.sceneId
    && left.revision === right.revision);
}
