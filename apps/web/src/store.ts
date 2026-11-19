import { create } from 'zustand';
import { addEdge, type Connection, type Edge, type Node } from '@xyflow/react';
import type { ComponentDefinition, ProjectDocument, ProjectGraph, SceneConfig, SceneDocument, StudioEdge, StudioNode, StudioNodeData, TimelineEvent } from './types';
import { animationGroupOwners, isTimelineAnimation } from './connectionValidation';

type StudioState = {
  nodes: StudioNode[];
  edges: StudioEdge[];
  timeline: TimelineEvent[];
  scene: SceneConfig;
  project: ProjectDocument | null;
  dirty: boolean;
  selectedNodeId: string | null;
  components: ComponentDefinition[];
  /** Messages from the last compile, by node; empty while the compiled result is stale. Shown as a badge on node cards. */
  nodeIssues: Record<string, string[]>;
  /** Bumped whenever a different graph is loaded (a project, example, import, draft or scene), so the canvas frames it. */
  graphLoads: number;
  historyPast: GraphSnapshot[];
  historyFuture: GraphSnapshot[];
  clipboard: GraphClipboard | null;
  pasteCount: number;
  setNodes: (nodes: Node[]) => void;
  setEdges: (edges: Edge[]) => void;
  setComponents: (components: ComponentDefinition[]) => void;
  setNodeIssues: (issues: Record<string, string[]>) => void;
  setProject: (project: ProjectDocument | null) => void;
  setTimeline: (timeline: TimelineEvent[]) => void;
  setScene: (scene: SceneConfig) => void;
  setSelectedNodeId: (id: string | null) => void;
  beginHistory: () => void;
  undo: () => void;
  redo: () => void;
  copyNodes: (ids: string[]) => void;
  pasteNodes: () => void;
  duplicateNodes: (ids: string[]) => void;
  addNode: (component: ComponentDefinition, position: { x: number; y: number }) => string;
  /** Add a block already wired to one end of an existing block, as a single undo step. */
  addConnectedNode: (component: ComponentDefinition, position: { x: number; y: number }, link: NodeLink) => string;
  updateParameter: (nodeId: string, name: string, value: unknown) => void;
  connect: (connection: Connection) => void;
  removeNodes: (ids: string[], edgeIds?: string[]) => void;
  markSaved: (project: ProjectDocument) => void;
  loadProject: (project: ProjectDocument) => void;
  applyGeneratedGraph: (graph: ProjectDocument['graph'], timeline: TimelineEvent[], scene?: SceneConfig) => void;
  insertGraphTemplate: (graph: ProjectGraph, timeline: TimelineEvent[]) => string | null;
  selectScene: (sceneId: string) => void;
};

export type NodeLink = {
  /** The existing block and the handle the wire starts from. */
  nodeId: string; handleId: string; handleType: 'source' | 'target';
  /** The port of the new block that takes the other end. */
  portId: string;
  /** Select the new block (default) or keep the current selection. */
  select?: boolean;
};

type GraphSnapshot = {
  nodes: StudioNode[];
  edges: StudioEdge[];
  timeline: TimelineEvent[];
  scene: SceneConfig;
};

type GraphClipboard = Pick<GraphSnapshot, 'nodes' | 'edges' | 'timeline'>;

const HISTORY_LIMIT = 100;

const defaultScene: SceneConfig = { background: '#101722', quality: 'preview', frameRate: 30, frameWidth: 14.222, frameHeight: 8 };

function nodeDataFor(component: ComponentDefinition): StudioNodeData {
  return {
    componentId: component.id,
    name: component.name,
    category: component.category,
    description: component.description,
    kind: component.kind,
    executionBehavior: component.executionBehavior,
    parameters: Object.fromEntries(Object.entries(component.parameters).map(([key, spec]) => [key, spec.default])),
    inputs: component.inputs,
    outputs: component.outputs,
  };
}

function makeTimelineEvent(nodeId: string, timeline: TimelineEvent[]): TimelineEvent {
  const end = timeline.reduce((latest, event) => Math.max(latest, event.start + event.duration), 0);
  return { id: crypto.randomUUID(), nodeId, start: end, duration: 1, easing: 'linear' };
}

function regroupTimeline(state: StudioState, nodes: StudioNode[], edges: StudioEdge[]): TimelineEvent[] {
  const before = animationGroupOwners(state.nodes, state.edges);
  const after = animationGroupOwners(nodes, edges);
  if (!before.size && !after.size) return state.timeline;
  const timeline = state.timeline.filter((event) => !after.has(event.nodeId));
  for (const node of nodes) {
    if (before.has(node.id) && !after.has(node.id) && !timeline.some((event) => event.nodeId === node.id)) {
      timeline.push(makeTimelineEvent(node.id, timeline));
    }
  }
  return timeline;
}

function normalizeGraphNode(node: StudioNode): ProjectDocument['graph']['nodes'][number] {
  return {
    id: node.id,
    componentId: node.data.componentId,
    parameters: node.data.parameters,
    position: node.position,
  };
}

function projectGraph(nodes: StudioNode[], edges: StudioEdge[]): ProjectDocument['graph'] {
  return {
    schemaVersion: '1.0.0',
    nodes: nodes.map(normalizeGraphNode),
    edges: edges.map((edge) => ({
      id: edge.id,
      source: edge.source,
      target: edge.target,
      sourceHandle: edge.sourceHandle ?? 'object',
      targetHandle: edge.targetHandle ?? 'object',
    })),
  };
}

function snapshot(state: Pick<StudioState, 'nodes' | 'edges' | 'timeline' | 'scene'>): GraphSnapshot {
  return structuredClone({ nodes: state.nodes, edges: state.edges, timeline: state.timeline, scene: state.scene });
}

// Consecutive edits of one parameter (typing a number, dragging a slider) form a single undo step.
const PARAMETER_MERGE_MS = 1200;
let lastParameterEdit: { key: string; at: number } | null = null;

function historyBeforeChange(state: StudioState, mergeKey?: string): Pick<StudioState, 'historyPast' | 'historyFuture'> {
  const now = Date.now();
  if (mergeKey && lastParameterEdit?.key === mergeKey && now - lastParameterEdit.at < PARAMETER_MERGE_MS && state.historyPast.length > 0) {
    lastParameterEdit = { key: mergeKey, at: now };
    return { historyPast: state.historyPast, historyFuture: [] };
  }
  lastParameterEdit = mergeKey ? { key: mergeKey, at: now } : null;
  return {
    historyPast: [...state.historyPast, snapshot(state)].slice(-HISTORY_LIMIT),
    historyFuture: [],
  };
}

function sameNodeGraph(left: StudioNode[], right: StudioNode[]): boolean {
  if (left.length !== right.length) return false;
  const rightById = new Map(right.map((node) => [node.id, node]));
  return left.every((node) => {
    const candidate = rightById.get(node.id);
    return Boolean(candidate && candidate.data.componentId === node.data.componentId
      && candidate.position.x === node.position.x && candidate.position.y === node.position.y
      && JSON.stringify(candidate.data.parameters) === JSON.stringify(node.data.parameters));
  });
}

function edgeGraphChanged(current: StudioEdge[], next: Edge[]): boolean {
  if (current.length !== next.length) return true;
  const nextById = new Map(next.map((edge) => [edge.id, edge]));
  return current.some((edge) => {
    const candidate = nextById.get(edge.id);
    return !candidate || candidate.source !== edge.source || candidate.target !== edge.target
      || candidate.sourceHandle !== edge.sourceHandle || candidate.targetHandle !== edge.targetHandle;
  });
}

function nextNodeId(): string {
  return crypto.randomUUID().replaceAll('-', '').slice(0, 12);
}

export const useStudio = create<StudioState>((set, get) => ({
  nodes: [],
  edges: [],
  timeline: [],
  scene: defaultScene,
  project: null,
  dirty: false,
  selectedNodeId: null,
  components: [],
  nodeIssues: {},
  graphLoads: 0,
  historyPast: [],
  historyFuture: [],
  clipboard: null,
  pasteCount: 0,
  setNodes: (nodes) => set((state) => {
    const nextNodes = nodes as StudioNode[];
    const graphChanged = !sameNodeGraph(state.nodes, nextNodes);
    return { nodes: nextNodes, dirty: state.dirty || graphChanged };
  }),
  setEdges: (edges) => set((state) => {
    const graphChanged = edgeGraphChanged(state.edges, edges);
    return {
      ...(graphChanged ? historyBeforeChange(state) : {}),
      edges,
      timeline: graphChanged ? regroupTimeline(state, state.nodes, edges) : state.timeline,
      dirty: state.dirty || graphChanged,
    };
  }),
  setComponents: (components) => set({ components }),
  setNodeIssues: (nodeIssues) => set({ nodeIssues }),
  setProject: (project) => set({ project }),
  setTimeline: (timeline) => set((state) => {
    const owners = animationGroupOwners(state.nodes, state.edges);
    timeline = timeline.filter((event) => !owners.has(event.nodeId));
    if (JSON.stringify(state.timeline) === JSON.stringify(timeline)) return state;
    return { ...historyBeforeChange(state), timeline, dirty: true };
  }),
  setScene: (scene) => set((state) => {
    if (JSON.stringify(state.scene) === JSON.stringify(scene)) return state;
    return { ...historyBeforeChange(state), scene, dirty: true };
  }),
  setSelectedNodeId: (selectedNodeId) => set({ selectedNodeId }),
  beginHistory: () => set((state) => historyBeforeChange(state)),
  undo: () => set((state) => {
    lastParameterEdit = null;
    const previous = state.historyPast.at(-1);
    if (!previous) return state;
    return {
      ...previous,
      historyPast: state.historyPast.slice(0, -1),
      historyFuture: [snapshot(state), ...state.historyFuture].slice(0, HISTORY_LIMIT),
      selectedNodeId: null,
      dirty: true,
    };
  }),
  redo: () => set((state) => {
    lastParameterEdit = null;
    const next = state.historyFuture[0];
    if (!next) return state;
    return {
      ...next,
      historyPast: [...state.historyPast, snapshot(state)].slice(-HISTORY_LIMIT),
      historyFuture: state.historyFuture.slice(1),
      selectedNodeId: null,
      dirty: true,
    };
  }),
  copyNodes: (ids) => set((state) => {
    const selected = state.nodes.filter((node) => ids.includes(node.id));
    if (!selected.length) return { clipboard: null, pasteCount: 0 };
    const selectedIds = new Set(selected.map((node) => node.id));
    const clipboard: GraphClipboard = structuredClone({
      nodes: selected,
      edges: state.edges.filter((edge) => selectedIds.has(edge.source) && selectedIds.has(edge.target)),
      timeline: state.timeline.filter((event) => selectedIds.has(event.nodeId)),
    });
    return { clipboard, pasteCount: 0 };
  }),
  pasteNodes: () => set((state) => {
    const clipboard = state.clipboard;
    if (!clipboard?.nodes.length) return state;
    const idMap = new Map(clipboard.nodes.map((node) => [node.id, nextNodeId()]));
    const offset = 36 * (state.pasteCount + 1);
    const nodes = clipboard.nodes.map((node, index) => ({
      ...structuredClone(node),
      id: idMap.get(node.id)!,
      position: { x: node.position.x + offset, y: node.position.y + offset },
      selected: index === 0,
    }));
    const edges = clipboard.edges.map((edge) => ({
      ...structuredClone(edge),
      id: crypto.randomUUID(),
      source: idMap.get(edge.source)!,
      target: idMap.get(edge.target)!,
    }));
    const currentEnd = state.timeline.reduce((end, event) => Math.max(end, event.start + event.duration), 0);
    const clipboardStart = clipboard.timeline.length ? Math.min(...clipboard.timeline.map((event) => event.start)) : 0;
    const nodeIds = new Set(idMap.values());
    const timeline: TimelineEvent[] = clipboard.timeline.map((event) => ({
      ...event,
      id: crypto.randomUUID(),
      nodeId: idMap.get(event.nodeId)!,
      start: currentEnd + event.start - clipboardStart,
    })).filter((event) => nodeIds.has(event.nodeId));
    const originalOwners = animationGroupOwners(state.nodes, state.edges);
    const copiedOwners = animationGroupOwners(nodes, edges);
    for (const [originalId, newId] of idMap) {
      if (originalOwners.has(originalId) && !copiedOwners.has(newId)) {
        timeline.push(makeTimelineEvent(newId, [...state.timeline, ...timeline]));
      }
    }
    return {
      ...historyBeforeChange(state),
      nodes: [...state.nodes.map((node) => ({ ...node, selected: false })), ...nodes],
      edges: [...state.edges, ...edges],
      timeline: [...state.timeline, ...timeline],
      selectedNodeId: nodes[0]?.id ?? null,
      pasteCount: state.pasteCount + 1,
      dirty: true,
    };
  }),
  duplicateNodes: (ids) => {
    get().copyNodes(ids);
    get().pasteNodes();
  },
  addNode: (component, position) => {
    const id = nextNodeId();
    const node: StudioNode = { id, type: 'studio', position, data: nodeDataFor(component), selected: true };
    set((state) => {
      const nodes = [...state.nodes.map((entry) => ({ ...entry, selected: false })), node];
      const timeline = isTimelineAnimation(component)
        ? [...state.timeline, makeTimelineEvent(id, state.timeline)] : state.timeline;
      return { ...historyBeforeChange(state), nodes, timeline, selectedNodeId: id, dirty: true };
    });
    return id;
  },
  addConnectedNode: (component, position, link) => {
    const id = nextNodeId();
    const select = link.select ?? true;
    const node: StudioNode = { id, type: 'studio', position, data: nodeDataFor(component), selected: select };
    set((state) => {
      const nodes = [...(select ? state.nodes.map((entry) => ({ ...entry, selected: false })) : state.nodes), node];
      const connection = link.handleType === 'source'
        ? { source: link.nodeId, sourceHandle: link.handleId, target: id, targetHandle: link.portId }
        : { source: id, sourceHandle: link.portId, target: link.nodeId, targetHandle: link.handleId };
      const edges = addEdge({ ...connection, id: crypto.randomUUID(), type: 'smoothstep', animated: true }, state.edges);
      const scheduled = isTimelineAnimation(component) ? [...state.timeline, makeTimelineEvent(id, state.timeline)] : state.timeline;
      const timeline = regroupTimeline({ ...state, timeline: scheduled }, nodes, edges);
      return { ...historyBeforeChange(state), nodes, edges, timeline, selectedNodeId: select ? id : state.selectedNodeId, dirty: true };
    });
    return id;
  },
  updateParameter: (nodeId, name, value) => set((state) => {
    const node = state.nodes.find((entry) => entry.id === nodeId);
    if (!node || JSON.stringify(node.data.parameters[name]) === JSON.stringify(value)) return state;
    return {
      ...historyBeforeChange(state, `${nodeId}::${name}`),
      nodes: state.nodes.map((node) => node.id === nodeId
        ? { ...node, data: { ...node.data, parameters: { ...node.data.parameters, [name]: value } } }
        : node),
      dirty: true,
    };
  }),
  connect: (connection) => get().setEdges(addEdge({ ...connection, id: crypto.randomUUID(), type: 'smoothstep', animated: true }, get().edges)),
  removeNodes: (ids, edgeIds = []) => set((state) => {
    const removedEdgeIds = new Set(edgeIds);
    if (!state.nodes.some((node) => ids.includes(node.id)) && !state.edges.some((edge) => removedEdgeIds.has(edge.id))) return state;
    const nodes = state.nodes.filter((node) => !ids.includes(node.id));
    // One history entry covers the nodes and every connection removed with them.
    const edges = state.edges.filter((edge) => !removedEdgeIds.has(edge.id) && !ids.includes(edge.source) && !ids.includes(edge.target));
    return {
      ...historyBeforeChange(state),
      nodes,
      edges,
      timeline: regroupTimeline(state, nodes, edges).filter((event) => !ids.includes(event.nodeId)),
      selectedNodeId: ids.includes(state.selectedNodeId ?? '') ? null : state.selectedNodeId,
      dirty: true,
    };
  }),
  markSaved: (project) => set({ project, dirty: false }),
  loadProject: (project) => {
    const scenes = project.scenes?.length ? project.scenes : [{
      id: project.activeSceneId ?? project.id,
      name: project.name,
      graph: project.graph,
      timeline: project.timeline,
      rendererConfig: project.scene,
      createdAt: project.createdAt,
      updatedAt: project.updatedAt,
    } satisfies SceneDocument];
    const active = scenes.find((scene) => scene.id === project.activeSceneId) ?? scenes[0];
    const scene = { ...defaultScene, ...active.rendererConfig };
    const timeline = active.timeline ?? [];
    const normalized: ProjectDocument = {
      ...project,
      scenes,
      activeSceneId: active.id,
      graph: active.graph,
      timeline,
      scene,
    };
    const componentMap = new Map(get().components.map((component) => [component.id, component]));
    const nodes: StudioNode[] = active.graph.nodes.map((node) => {
      const component = componentMap.get(node.componentId);
      if (!component) throw new Error(`This project uses an unavailable component: ${node.componentId}`);
      return {
        id: node.id,
        type: 'studio',
        position: { x: node.position?.x ?? 0, y: node.position?.y ?? 0 },
        data: {
          componentId: component.id,
          name: component.name,
          category: component.category,
          description: component.description,
          kind: component.kind,
          executionBehavior: component.executionBehavior,
          parameters: node.parameters ?? {},
          inputs: component.inputs,
          outputs: component.outputs,
        },
      };
    });
    const edges: StudioEdge[] = (active.graph.edges ?? []).map((edge) => ({
      ...edge,
      sourceHandle: edge.sourceHandle ?? 'object',
      targetHandle: edge.targetHandle ?? 'object',
      type: 'smoothstep',
      animated: true,
    }));
    set({ nodes, edges, timeline, scene, project: normalized, dirty: false, graphLoads: get().graphLoads + 1,
      selectedNodeId: null, historyPast: [], historyFuture: [], clipboard: null, pasteCount: 0 });
  },
  applyGeneratedGraph: (graph, timeline, scene) => {
    const componentMap = new Map(get().components.map((component) => [component.id, component]));
    const nodes: StudioNode[] = graph.nodes.map((node) => {
      const component = componentMap.get(node.componentId);
      if (!component) throw new Error(`Generated graph uses an unavailable component: ${node.componentId}`);
      return {
        id: node.id,
        type: 'studio',
        position: node.position,
        data: {
          componentId: component.id,
          name: component.name,
          category: component.category,
          description: component.description,
          kind: component.kind,
          executionBehavior: component.executionBehavior,
          parameters: node.parameters,
          inputs: component.inputs,
          outputs: component.outputs,
        },
      };
    });
    const edges: StudioEdge[] = graph.edges.map((edge) => ({ ...edge, type: 'smoothstep', animated: true }));
    const previous = get();
    const previousNodeIds = new Set(previous.nodes.map((node) => node.id));
    // Select the first added node; otherwise keep the user's selection if that node survived the edit.
    const kept = previous.selectedNodeId && nodes.some((node) => node.id === previous.selectedNodeId) ? previous.selectedNodeId : null;
    const selectedNodeId = nodes.find((node) => !previousNodeIds.has(node.id))?.id ?? kept;
    const selectedNodes = nodes.map((node) => node.id === selectedNodeId ? { ...node, selected: true } : node);
    set((state) => ({ ...historyBeforeChange(state), nodes: selectedNodes, edges, timeline, scene: scene ?? state.scene, selectedNodeId, dirty: true }));
  },
  insertGraphTemplate: (graph, templateTimeline) => {
    const state = get();
    const componentMap = new Map(state.components.map((component) => [component.id, component]));
    const missing = graph.nodes.find((node) => !componentMap.has(node.componentId));
    if (missing) throw new Error(`Saved graph uses an unavailable component: ${missing.componentId}`);
    if (!graph.nodes.length) return null;
    const currentHasSceneSettings = state.nodes.some((node) => node.data.category === 'Scene');
    const templateHasSceneSettings = graph.nodes.some((node) => componentMap.get(node.componentId)?.category === 'Scene');
    if (currentHasSceneSettings && templateHasSceneSettings) {
      throw new Error('This saved graph contains scene settings. Insert it into a scene without existing scene settings.');
    }

    const idMap = new Map(graph.nodes.map((node) => [node.id, nextNodeId()]));
    if (graph.edges.some((edge) => !idMap.has(edge.source) || !idMap.has(edge.target))
      || templateTimeline.some((event) => !idMap.has(event.nodeId))) {
      throw new Error('This saved graph contains a connection or timeline event with a missing node.');
    }
    const offset = 72 + (state.nodes.length % 5) * 28;
    const nodes: StudioNode[] = graph.nodes.map((node, index) => {
      const component = componentMap.get(node.componentId)!;
      const data: StudioNodeData = {
        componentId: component.id,
        name: component.name,
        category: component.category,
        description: component.description,
        kind: component.kind,
        executionBehavior: component.executionBehavior,
        parameters: structuredClone(node.parameters),
        inputs: component.inputs,
        outputs: component.outputs,
      };
      return {
        id: idMap.get(node.id)!, type: 'studio',
        position: { x: node.position.x + offset, y: node.position.y + offset }, data,
        selected: index === 0,
      };
    });
    const edges: StudioEdge[] = graph.edges.map((edge) => ({
      id: crypto.randomUUID(),
      source: idMap.get(edge.source)!,
      target: idMap.get(edge.target)!,
      sourceHandle: edge.sourceHandle,
      targetHandle: edge.targetHandle,
      type: 'smoothstep',
      animated: true,
    }));
    const currentEnd = state.timeline.reduce((end, event) => Math.max(end, event.start + event.duration), 0);
    const templateStart = templateTimeline.length ? Math.min(...templateTimeline.map((event) => event.start)) : 0;
    const timeline = templateTimeline.map((event) => ({
      ...event,
      id: crypto.randomUUID(),
      nodeId: idMap.get(event.nodeId)!,
      start: currentEnd + event.start - templateStart,
    }));
    const firstNodeId = nodes[0].id;
    set((current) => ({
      ...historyBeforeChange(current),
      nodes: [...current.nodes.map((node) => ({ ...node, selected: false })), ...nodes],
      edges: [...current.edges, ...edges],
      timeline: [...current.timeline, ...timeline],
      selectedNodeId: firstNodeId,
      dirty: true,
    }));
    return firstNodeId;
  },
  selectScene: (sceneId) => {
    const state = get();
    if (!state.project) return;
    const currentDocument = toProjectDocument(state);
    const nextScene = currentDocument.scenes?.find((scene) => scene.id === sceneId);
    if (!nextScene || currentDocument.activeSceneId === sceneId) return;
    const project: ProjectDocument = {
      ...currentDocument,
      activeSceneId: nextScene.id,
      graph: nextScene.graph,
      timeline: nextScene.timeline,
      scene: nextScene.rendererConfig,
      updatedAt: new Date().toISOString(),
    };
    get().loadProject(project);
    set({ project, dirty: true });
  },
}));

export function toProjectDocument(state: StudioState, name?: string, project = state.project): ProjectDocument {
  const now = new Date().toISOString();
  const graph = projectGraph(state.nodes, state.edges);
  const sceneId = project?.activeSceneId ?? project?.scenes?.[0]?.id ?? project?.id ?? crypto.randomUUID();
  const previousScenes = project?.scenes ?? [];
  const previousActive = previousScenes.find((scene) => scene.id === sceneId);
  const activeScene: SceneDocument = {
    id: sceneId,
    name: previousActive?.name ?? 'Main',
    graph,
    timeline: state.timeline,
    rendererConfig: state.scene,
    createdAt: previousActive?.createdAt ?? project?.createdAt ?? now,
    updatedAt: now,
  };
  const scenes = [activeScene, ...previousScenes.filter((scene) => scene.id !== sceneId)];
  return {
    schemaVersion: '1.0.0',
    id: project?.id ?? crypto.randomUUID(),
    name: (name ?? project?.name ?? 'Untitled Scene').trim() || 'Untitled Scene',
    graph,
    timeline: state.timeline,
    scene: state.scene,
    scenes,
    activeSceneId: sceneId,
    assets: project?.assets ?? [],
    sourceVersion: project?.sourceVersion ?? '1.0.0',
    createdAt: project?.createdAt ?? now,
    updatedAt: now,
  };
}
