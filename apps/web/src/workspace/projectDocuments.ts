import { base64ToArrayBuffer, type EmbeddedProjectAsset } from '../portableAssets';
import { toProjectDocument, useStudio } from '../store';
import { proposalBaseIdentity, sceneRevision, type SceneRevisionIdentity } from '../sceneRevision';
import type { ComponentDefinition, ProjectDocument, SceneConfig, StudioNode } from '../types';

export type PendingProjectAsset = { localId: string; name: string; mediaType: string; dataBase64: string };

export type PortableProjectFile = { format: 'manim-studio-project'; formatVersion: 1; project: ProjectDocument; embeddedAssets: EmbeddedProjectAsset[] };

export function projectFromApi(project: ProjectDocument): ProjectDocument {
  return project;
}

const STARTER_SCENE: SceneConfig = { background: '#101722', quality: 'preview', frameRate: 30, frameWidth: 14.222, frameHeight: 8 };

export function makeStarterGraph(components: ComponentDefinition[]): ProjectDocument {
  const byId = new Map(components.map((component) => [component.id, component]));
  const circle = byId.get('geometry.circle')!;
  const create = byId.get('animation.create')!;
  const shift = byId.get('animation.shift')!;
  const now = new Date().toISOString();
  return {
    schemaVersion: '1.0.0', id: crypto.randomUUID(), name: 'Circle transformation',
    graph: {
      schemaVersion: '1.0.0',
      nodes: [
        { id: 'circle', componentId: circle.id, parameters: { radius: 1.2, color: '#58a6ff' }, position: { x: 300, y: 160 } },
        { id: 'draw', componentId: create.id, parameters: {}, position: { x: 630, y: 125 } },
        { id: 'move', componentId: shift.id, parameters: { x: 2.5, y: 0 }, position: { x: 630, y: 290 } },
      ],
      edges: [
        { id: 'edge-circle-draw', source: 'circle', target: 'draw', sourceHandle: 'object', targetHandle: 'object' },
        { id: 'edge-circle-move', source: 'circle', target: 'move', sourceHandle: 'object', targetHandle: 'object' },
      ],
    },
    timeline: [
      { id: 'event-draw', nodeId: 'draw', start: 0, duration: 1.2 },
      { id: 'event-move', nodeId: 'move', start: 1.2, duration: 1.5 },
    ],
    scene: { ...STARTER_SCENE },
    createdAt: now, updatedAt: now,
  };
}

/** What New project opens: a scene to fill. */
export function makeEmptyProject(): ProjectDocument {
  const now = new Date().toISOString();
  return {
    schemaVersion: '1.0.0', id: crypto.randomUUID(), name: 'Untitled Scene',
    graph: { schemaVersion: '1.0.0', nodes: [], edges: [] }, timeline: [], scene: { ...STARTER_SCENE },
    createdAt: now, updatedAt: now,
  };
}

export function apiGraph(nodes: StudioNode[], edges: ReturnType<typeof useStudio.getState>['edges']) {
  const project = toProjectDocument({ ...useStudio.getState(), nodes, edges });
  return project.graph;
}

export function captureSceneIdentity(state: ReturnType<typeof useStudio.getState>, draftKey: string | null, fallbackSceneId: string): SceneRevisionIdentity {
  const projectId = state.project?.id ?? draftKey ?? 'unsaved';
  const sceneId = state.project?.activeSceneId ?? fallbackSceneId;
  return {
    projectId,
    sceneId,
    revision: sceneRevision(projectId, sceneId, apiGraph(state.nodes, state.edges), state.timeline, state.scene),
  };
}

export function captureProposalIdentity(state: ReturnType<typeof useStudio.getState>, draftKey: string | null, fallbackSceneId: string): SceneRevisionIdentity {
  const projectId = state.project?.id ?? draftKey ?? 'unsaved';
  const sceneId = state.project?.activeSceneId ?? fallbackSceneId;
  const graph = apiGraph(state.nodes, state.edges);
  return proposalBaseIdentity({ projectId, sceneId, revision: sceneRevision(projectId, sceneId, graph, state.timeline, state.scene) }, graph);
}

export function sceneIdForDraft(project: ProjectDocument | null, draftKey: string | null) {
  return project?.activeSceneId ?? project?.scenes?.[0]?.id ?? project?.id ?? draftKey ?? 'main';
}

export function proposalScene(state: ReturnType<typeof useStudio.getState>, identity: SceneRevisionIdentity) {
  return { graph: apiGraph(state.nodes, state.edges), timeline: state.timeline, scene: state.scene,
    projectId: identity.projectId, sceneId: identity.sceneId };
}

export function fileSlug(name: string): string {
  return name.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '') || 'manim-scene';
}

export const IS_MAC = typeof navigator !== 'undefined' && /Mac|iPhone|iPad/.test(navigator.platform);

export function portableAssetFile(asset: PendingProjectAsset): File {
  return new File([base64ToArrayBuffer(asset.dataBase64)], asset.name, { type: asset.mediaType });
}
