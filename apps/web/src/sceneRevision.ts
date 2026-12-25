import type { ProjectGraph, SceneConfig, TimelineEvent } from './types';

export type SceneRevisionIdentity = {
  projectId: string;
  sceneId: string;
  revision: string;
};


export type SceneContentGraph = Omit<ProjectGraph, 'nodes'> & {
  nodes: Array<Omit<ProjectGraph['nodes'][number], 'position'>>;
};

function record(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === 'object' && !Array.isArray(value);
}
function withoutCanvasPosition<T extends { position?: unknown }>(node: T): Omit<T, 'position'> {
  const content = { ...node };
  delete content.position;
  return content;
}
// Only this top-level editor field is non-rendering. A parameter named "position" is scene content.
function renderGraph(graph: unknown): unknown {
  if (!record(graph) || !Array.isArray(graph.nodes) || !graph.nodes.some((n) => record(n) && 'position' in n)) return graph;
  return { ...graph, nodes: graph.nodes.map((n: unknown) => record(n) ? withoutCanvasPosition(n) : n) };
}
function sameFields(left: Record<string, unknown>, right: Record<string, unknown>, skip: (key: string) => boolean): boolean {
  if (left === right) return true;
  const keys = Object.keys(left).filter((key) => !skip(key));
  return keys.length === Object.keys(right).filter((key) => !skip(key)).length
    && keys.every((key) => Object.prototype.hasOwnProperty.call(right, key) && Object.is(left[key], right[key]));
}
const skipLayout = (key: string) => key === 'position';
const skipGraphArrays = (key: string) => key === 'nodes' || key === 'edges';
const skipNothing = () => false;

/** Editor-local selector. The immutable API projection preserves parameter references during a drag. */
export function createSceneContentSelector() {
  let previous: ProjectGraph | undefined;
  let content: SceneContentGraph | undefined;
  return (graph: ProjectGraph): SceneContentGraph => {
    const last = previous;
    if (last && content && (last === graph || (
      sameFields(last, graph, skipGraphArrays)
      && last.nodes.length === graph.nodes.length && last.edges.length === graph.edges.length
      && graph.nodes.every((node, i) => sameFields(last.nodes[i], node, skipLayout))
      && graph.edges.every((edge, i) => sameFields(last.edges[i], edge, skipNothing))
    ))) {
      previous = graph;
      return content;
    }
    previous = graph;
    content = { ...graph, nodes: graph.nodes.map(withoutCanvasPosition) };
    return content;
  };
}

/** Server patches, unlike compiled outputs, match the layout and wire order.
 * Carry coordinates for live proposals without serializing the full graph again on every drag. */
export function proposalBaseIdentity(content: SceneRevisionIdentity, graph: ProjectGraph): SceneRevisionIdentity {
  const layout = graph.nodes.map((node) => node.position ? `${node.position.x},${node.position.y}` : '?').join(';');
  return { ...content, revision: `${content.revision}|${layout}` };
}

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
  return hash(canonical({ projectId, sceneId, graph: renderGraph(graph), timeline, scene }));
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
  formulas: string = 'latex',
): string {
  return hash(canonical({
    kind: 'composition',
    projectId,
    sceneId,
    graph: renderGraph(graph),
    timeline,
    scene,
    audioTracks: Array.isArray(audioTracks) ? audioTracks : [],
    rendererBackend,
    ...(formulas === 'latex' ? {} : { formulas }),
  }));
}

/** Older render manifests store the full scene digest, including node layout. Only translate an
 * exact same-project/scene/quality match at history selection; never change the manifest revision. */
export function resolveHistoricalSceneIdentity(
  stored: SceneRevisionIdentity, current: SceneRevisionIdentity, otherQuality: SceneRevisionIdentity,
  graph: ProjectGraph, timeline: TimelineEvent[], scene: SceneConfig,
): SceneRevisionIdentity {
  if (stored.projectId !== current.projectId || stored.sceneId !== current.sceneId
    || !/^[0-9a-f]{16}$/.test(stored.revision)
    || sameSceneRevision(stored, current) || sameSceneRevision(stored, otherQuality)) return stored;
  const { projectId, sceneId } = current;
  const legacy = (config: SceneConfig) => hash(canonical({ projectId, sceneId, graph, timeline, scene: config }));
  if (stored.revision === legacy(scene)) return current;
  if (stored.revision === legacy({ ...scene, quality: scene.quality === 'preview' ? 'production' : 'preview' })) return otherQuality;
  return stored;
}

export function proposalRecoveryRevision(projectId: string, sceneId: string, graph: unknown, timeline: TimelineEvent[], scene: SceneConfig): string {
  const normalizedTimeline = timeline.map((event) => ({ ...event, easing: event.easing ?? 'linear' }));
  const normalizedScene = { ...scene, pixelWidth: scene.pixelWidth ?? null, pixelHeight: scene.pixelHeight ?? null };
  // Persisted recovery keys predate the render/layout split; server patches are layout-sensitive.
  return hash(canonical({ projectId, sceneId, graph, timeline: normalizedTimeline, scene: normalizedScene }));
}

export function sameSceneRevision(left: SceneRevisionIdentity | null | undefined, right: SceneRevisionIdentity | null | undefined): boolean {
  return Boolean(left && right
    && left.projectId === right.projectId
    && left.sceneId === right.sceneId
    && left.revision === right.revision);
}
