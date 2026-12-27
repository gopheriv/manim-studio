import { create } from 'zustand';
import { addEdge, type Connection, type Edge, type Node } from '@xyflow/react';
import type {
  AudioClip,
  Chapter,
  ComponentDefinition,
  Macro,
  Placement2D,
  ProjectDocument,
  ProjectGraph,
  SceneConfig,
  SceneDocument,
  StudioEdge,
  StudioNode,
  StudioNodeData,
  TimelineEvent,
} from './types';
import { animationGroupOwners, isTimelineAnimation } from './connectionValidation';
import { cleanPlacement } from './placement';
import { bindingSources, dropBindingsTo, patchBindings, remapBindings, withBindings, type BindingPatch } from './bindings';
import { blockSize, clearedForFrame, clearOffset, pasteOffset } from './canvasLayout';
import { innerId, remapMacro } from './macros';
import { chapterByNode, createChapter, moveToChapter, nextChapterColor, pruneChapters } from './chapters';
import { deepEqual } from './utils/deepEqual';

type ParameterEditStamp = { key: string; at: number };

type StudioState = {
  nodes: StudioNode[];
  edges: StudioEdge[];
  timeline: TimelineEvent[];
  audioTracks: AudioClip[];
  chapters: Chapter[];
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
  lastParameterEdit: ParameterEditStamp | null;
  clipboard: GraphClipboard | null;
  /** Bumped whenever copies are pasted, so the canvas brings them into view. */
  pasteCount: number;
  /** Bumped whenever the blocks are laid out anew, so the canvas frames them. */
  layoutCount: number;
  /** A block chosen outside the canvas, which the canvas brings into view. */
  revealed: { nodeId: string; count: number } | null;
  revealBlock: (nodeId: string) => void;
  setNodes: (nodes: Node[]) => void;
  setEdges: (edges: Edge[]) => void;
  setComponents: (components: ComponentDefinition[]) => void;
  setNodeIssues: (issues: Record<string, string[]>) => void;
  setProject: (project: ProjectDocument | null) => void;
  /** Edits with the same `mergeKey` in quick succession (typing a time, nudging a clip) are one undo step. */
  setTimeline: (timeline: TimelineEvent[], mergeKey?: string) => void;
  setAudioTracks: (audioTracks: AudioClip[]) => void;
  addAudioClip: (clip: AudioClip) => void;
  updateAudioClip: (clipId: string, patch: Partial<AudioClip>) => void;
  removeAudioClip: (clipId: string) => void;
  setScene: (scene: SceneConfig) => void;
  /** Groups blocks into a new chapter, taking them out of the one they were in. Returns the chapter's id. */
  addChapter: (nodeIds: string[], name?: string) => string | null;
  updateChapter: (id: string, patch: Partial<Pick<Chapter, 'name' | 'color'>>) => void;
  /** Removes the grouping only; the blocks stay. */
  removeChapter: (id: string) => void;
  /** Moves blocks into a chapter, or out of all of them. Part of a block drag, so it adds no undo step of its own. */
  assignChapter: (nodeIds: string[], chapterId: string | null) => void;
  setSelectedNodeId: (id: string | null) => void;
  /** Chapters drawn as one short frame. Reusable blocks start that way. Not part of the document. */
  folded: ReadonlySet<string>;
  setFolded: (change: (folded: ReadonlySet<string>) => ReadonlySet<string>) => void;
  /** The reusable block whose settings are shown; null while a block is selected. */
  selectedMacroId: string | null;
  selectMacro: (chapterId: string | null) => void;
  /** Makes blocks (a chapter's, when it is given) usable as one block, or changes what that block shows. Returns its chapter. */
  makeMacro: (nodeIds: string[], name: string, macro: Macro, chapterId?: string) => string | null;
  /** The blocks stay, as a chapter. */
  openMacro: (chapterId: string) => void;
  beginHistory: () => void;
  undo: () => void;
  redo: () => void;
  copyNodes: (ids: string[]) => void;
  pasteNodes: () => void;
  duplicateNodes: (ids: string[]) => void;
  addNode: (component: ComponentDefinition, position: { x: number; y: number }) => string;
  /** Add a block already wired to one end of an existing block, as a single undo step. */
  addConnectedNode: (component: ComponentDefinition, position: { x: number; y: number }, link: NodeLink) => string;
  /** Add a block with all its wires and its time on the timeline, as a single undo step. */
  insertBlock: (component: ComponentDefinition, position: { x: number; y: number }, plan?: BlockPlan) => string;
  selectAll: () => void;
  /** Leaves blocks out of the video, or shows only them; null puts them back. */
  setBypass: (nodeIds: string[], bypass: 'mute' | 'solo' | null) => void;
  /** Moves blocks on the canvas as a single undo step. */
  moveNodes: (positions: ReadonlyMap<string, { x: number; y: number }>) => void;
  updateParameter: (nodeId: string, name: string, value: unknown) => void;
  /** Sets several parameters of one node as a single undo step (a stage gizmo drag commits this way). */
  updateParameters: (nodeId: string, patch: Record<string, unknown>) => void;
  /** Changes parameters and placement of several blocks as a single undo step. `mergeKey` joins steps of one gesture. */
  changeBlocks: (changes: ReadonlyMap<string, BlockChange>, mergeKey?: string) => void;
  connect: (connection: Connection) => void;
  removeNodes: (ids: string[], edgeIds?: string[]) => void;
  markSaved: (project: ProjectDocument) => void;
  loadProject: (project: ProjectDocument) => void;
  applyGeneratedGraph: (graph: ProjectDocument['graph'], timeline: TimelineEvent[], scene?: SceneConfig) => void;
  /** With `macro` the blocks are added as one reusable block. */
  insertGraphTemplate: (graph: ProjectGraph, timeline: TimelineEvent[], macro?: { name: string; definition: Macro }) => string | null;
  selectScene: (sceneId: string) => void;
};

export type NodeLink = {
  /** The existing block and the handle the wire starts from. */
  nodeId: string;
  handleId: string;
  handleType: 'source' | 'target';
  /** The port of the new block that takes the other end. */
  portId: string;
  /** Select the new block (default) or keep the current selection. */
  select?: boolean;
};

export type BlockPlan = {
  links?: readonly NodeLink[];
  /** When its animation starts; the end of the timeline when it is not given. */
  start?: number;
  duration?: number;
  parameters?: Record<string, unknown>;
  /** Select the new block (default) or keep the current selection. */
  select?: boolean;
  /** Makes parameters of another block follow the new one, in the same undo step. */
  follow?: (created: StudioNode) => { nodeId: string; bindings: BindingPatch };
};

export type BlockChange = {
  parameters?: Record<string, unknown>;
  /** null takes it away. */
  placement?: Placement2D | null;
  /** By parameter; null gives it a value of its own again. */
  bindings?: BindingPatch;
};

/** What a saved block carries besides its parameters. Each is left out of the document while it is not used. */
type NodeExtras = Pick<ProjectGraph['nodes'][number], 'bypass' | 'placement' | 'bindings'>;

type GraphSnapshot = {
  nodes: StudioNode[];
  edges: StudioEdge[];
  timeline: TimelineEvent[];
  audioTracks: AudioClip[];
  chapters: Chapter[];
  scene: SceneConfig;
};

/** `chapters`: the reusable blocks that were copied whole. */
type GraphClipboard = Pick<GraphSnapshot, 'nodes' | 'edges' | 'timeline' | 'chapters'>;

const HISTORY_LIMIT = 100;
const PARAMETER_MERGE_MS = 1200;

const defaultScene: SceneConfig = {
  background: '#101722',
  quality: 'preview',
  frameRate: 30,
  frameWidth: 14.222,
  frameHeight: 8,
};

const componentIndexCache = new WeakMap<readonly ComponentDefinition[], ReadonlyMap<string, ComponentDefinition>>();

/** O(1) component catalog lookup cached per components array identity. */
export function componentMapFor(components: readonly ComponentDefinition[]): ReadonlyMap<string, ComponentDefinition> {
  let index = componentIndexCache.get(components);
  if (!index) {
    index = new Map(components.map((component) => [component.id, component]));
    componentIndexCache.set(components, index);
  }
  return index;
}

export function getComponentById(
  components: readonly ComponentDefinition[],
  id: string,
): ComponentDefinition | undefined {
  return componentMapFor(components).get(id);
}

function buildNodeData(component: ComponentDefinition, parameters?: Record<string, unknown>): StudioNodeData {
  return {
    componentId: component.id,
    name: component.name,
    category: component.category,
    description: component.description,
    kind: component.kind,
    executionBehavior: component.executionBehavior,
    parameters: parameters
      ?? Object.fromEntries(Object.entries(component.parameters).map(([key, spec]) => [key, spec.default])),
    inputs: component.inputs,
    outputs: component.outputs,
  };
}

function usedExtras({ bypass, placement, bindings }: NodeExtras): Pick<StudioNodeData, 'bypass' | 'placement' | 'bindings'> {
  const place = cleanPlacement(placement);
  return {
    ...(bypass ? { bypass } : {}),
    ...(place ? { placement: place } : {}),
    ...(bindings && Object.keys(bindings).length ? { bindings } : {}),
  };
}

function buildStudioNode(
  component: ComponentDefinition,
  id: string,
  position: { x: number; y: number },
  parameters?: Record<string, unknown>,
  selected?: boolean,
  extras: NodeExtras = {},
): StudioNode {
  return {
    id,
    type: 'studio',
    position,
    data: { ...buildNodeData(component, parameters), ...usedExtras(extras) },
    ...(selected !== undefined ? { selected } : {}),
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
    ...usedExtras(node.data),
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

function snapshot(state: Pick<StudioState, 'nodes' | 'edges' | 'timeline' | 'audioTracks' | 'chapters' | 'scene'>): GraphSnapshot {
  return structuredClone({
    nodes: state.nodes,
    edges: state.edges,
    timeline: state.timeline,
    audioTracks: state.audioTracks,
    chapters: state.chapters,
    scene: state.scene,
  });
}

// Consecutive edits of one parameter (typing a number, dragging a slider) form a single undo step.
/** An earlier or later document with what is selected now, so undoing a value does not close the settings it belongs to. */
function restored(document: GraphSnapshot, state: StudioState): GraphSnapshot & Pick<StudioState, 'selectedNodeId' | 'selectedMacroId'> {
  const chosen = new Set(state.nodes.filter((node) => node.selected).map((node) => node.id));
  return {
    ...document,
    nodes: document.nodes.map((node) => Boolean(node.selected) === chosen.has(node.id) ? node : { ...node, selected: chosen.has(node.id) }),
    selectedNodeId: document.nodes.some((node) => node.id === state.selectedNodeId) ? state.selectedNodeId : null,
    selectedMacroId: document.chapters.some((chapter) => chapter.macro && chapter.id === state.selectedMacroId) ? state.selectedMacroId : null,
  };
}

function historyBeforeChange(
  state: StudioState,
  mergeKey?: string,
): Pick<StudioState, 'historyPast' | 'historyFuture' | 'lastParameterEdit'> {
  const now = Date.now();
  if (
    mergeKey
    && state.lastParameterEdit?.key === mergeKey
    && now - state.lastParameterEdit.at < PARAMETER_MERGE_MS
    && state.historyPast.length > 0
  ) {
    return {
      historyPast: state.historyPast,
      historyFuture: [],
      lastParameterEdit: { key: mergeKey, at: now },
    };
  }
  return {
    historyPast: [...state.historyPast, snapshot(state)].slice(-HISTORY_LIMIT),
    historyFuture: [],
    lastParameterEdit: mergeKey ? { key: mergeKey, at: now } : null,
  };
}

function sameNodeGraph(left: StudioNode[], right: StudioNode[]): boolean {
  if (left.length !== right.length) return false;
  const rightById = new Map(right.map((node) => [node.id, node]));
  return left.every((node) => {
    const candidate = rightById.get(node.id);
    return Boolean(
      candidate
      && candidate.data.componentId === node.data.componentId
      && candidate.position.x === node.position.x
      && candidate.position.y === node.position.y
      && deepEqual(usedExtras(candidate.data), usedExtras(node.data))
      && deepEqual(candidate.data.parameters, node.data.parameters),
    );
  });
}

function edgeGraphChanged(current: StudioEdge[], next: Edge[]): boolean {
  if (current.length !== next.length) return true;
  const nextById = new Map(next.map((edge) => [edge.id, edge]));
  return current.some((edge) => {
    const candidate = nextById.get(edge.id);
    return (
      !candidate
      || candidate.source !== edge.source
      || candidate.target !== edge.target
      || candidate.sourceHandle !== edge.sourceHandle
      || candidate.targetHandle !== edge.targetHandle
    );
  });
}

function nextNodeId(): string {
  return crypto.randomUUID().replaceAll('-', '').slice(0, 12);
}

export const useStudio = create<StudioState>((set, get) => ({
  nodes: [],
  edges: [],
  timeline: [],
  audioTracks: [],
  chapters: [],
  scene: defaultScene,
  project: null,
  dirty: false,
  selectedNodeId: null,
  components: [],
  nodeIssues: {},
  graphLoads: 0,
  historyPast: [],
  historyFuture: [],
  lastParameterEdit: null,
  clipboard: null,
  pasteCount: 0,
  layoutCount: 0,
  revealed: null,
  revealBlock: (nodeId) => set((state) => ({ revealed: { nodeId, count: (state.revealed?.count ?? 0) + 1 } })),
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
  setTimeline: (timeline, mergeKey) => set((state) => {
    const owners = animationGroupOwners(state.nodes, state.edges);
    const filtered = timeline.filter((event) => !owners.has(event.nodeId));
    if (deepEqual(state.timeline, filtered)) return state;
    return { ...historyBeforeChange(state, mergeKey && `timeline::${mergeKey}`), timeline: filtered, dirty: true };
  }),
  setAudioTracks: (audioTracks) => set((state) => {
    if (deepEqual(state.audioTracks, audioTracks)) return state;
    return { ...historyBeforeChange(state), audioTracks, dirty: true };
  }),
  addAudioClip: (clip) => set((state) => ({
    ...historyBeforeChange(state),
    audioTracks: [...state.audioTracks, clip],
    dirty: true,
  })),
  updateAudioClip: (clipId, patch) => set((state) => {
    const existing = state.audioTracks.find((item) => item.id === clipId);
    if (!existing) return state;
    const updated = { ...existing, ...patch };
    if (deepEqual(existing, updated)) return state;
    return {
      ...historyBeforeChange(state, `audio::${clipId}`),
      audioTracks: state.audioTracks.map((item) => (item.id === clipId ? updated : item)),
      dirty: true,
    };
  }),
  removeAudioClip: (clipId) => set((state) => {
    if (!state.audioTracks.some((item) => item.id === clipId)) return state;
    return {
      ...historyBeforeChange(state),
      audioTracks: state.audioTracks.filter((item) => item.id !== clipId),
      dirty: true,
    };
  }),
  setScene: (scene) => set((state) => {
    if (deepEqual(state.scene, scene)) return state;
    return { ...historyBeforeChange(state), scene, dirty: true };
  }),
  addChapter: (nodeIds, name) => {
    const state = get();
    const members = state.nodes.filter((node) => nodeIds.includes(node.id)).map((node) => node.id);
    if (!members.length) return null;
    const id = crypto.randomUUID();
    set({ ...historyBeforeChange(state), nodes: clearedForFrame(new Set(members), state.nodes, state.chapters), chapters: createChapter(state.chapters, members, id, name), dirty: true });
    return id;
  },
  updateChapter: (id, patch) => set((state) => {
    const existing = state.chapters.find((chapter) => chapter.id === id);
    const name = patch.name?.trim().slice(0, 120) || existing?.name;
    if (!existing || !name) return state;
    const updated = { ...existing, ...patch, name };
    if (deepEqual(existing, updated)) return state;
    return { ...historyBeforeChange(state), chapters: state.chapters.map((chapter) => (chapter.id === id ? updated : chapter)), dirty: true };
  }),
  removeChapter: (id) => set((state) => {
    if (!state.chapters.some((chapter) => chapter.id === id)) return state;
    return { ...historyBeforeChange(state), chapters: state.chapters.filter((chapter) => chapter.id !== id), dirty: true };
  }),
  assignChapter: (nodeIds, chapterId) => set((state) => {
    const chapters = moveToChapter(state.chapters, nodeIds, chapterId);
    return chapters === state.chapters ? state : { chapters, dirty: true };
  }),
  setSelectedNodeId: (selectedNodeId) => set(selectedNodeId === null ? { selectedNodeId } : { selectedNodeId, selectedMacroId: null }),
  folded: new Set<string>(),
  setFolded: (change) => set((state) => {
    const folded = change(state.folded);
    return folded === state.folded ? state : { folded };
  }),
  selectedMacroId: null,
  selectMacro: (selectedMacroId) => set((state) => selectedMacroId === null ? { selectedMacroId } : {
    selectedMacroId, selectedNodeId: null, nodes: state.nodes.some((node) => node.selected) ? state.nodes.map((node) => node.selected ? { ...node, selected: false } : node) : state.nodes,
  }),
  makeMacro: (nodeIds, name, macro, chapterId) => {
    const state = get();
    const members = state.nodes.filter((node) => nodeIds.includes(node.id)).map((node) => node.id);
    const title = name.trim().slice(0, 120);
    if (!members.length || !title) return null;
    const id = chapterId ?? crypto.randomUUID().slice(0, 8);
    const chapters = (chapterId ? state.chapters : createChapter(state.chapters, members, id, title))
      .map((chapter) => chapter.id === id ? { ...chapter, name: title, macro } : chapter);
    const nodes = chapterId ? state.nodes : clearedForFrame(new Set(members), state.nodes, state.chapters);
    set({ ...historyBeforeChange(state), nodes, chapters, dirty: true, folded: new Set([...state.folded, id]) });
    get().selectMacro(id);
    return id;
  },
  openMacro: (chapterId) => set((state) => {
    if (!state.chapters.some((chapter) => chapter.id === chapterId && chapter.macro)) return state;
    return {
      ...historyBeforeChange(state), dirty: true, selectedMacroId: null, folded: new Set([...state.folded].filter((id) => id !== chapterId)),
      chapters: state.chapters.map((chapter) => {
        if (chapter.id !== chapterId) return chapter;
        const plain = { ...chapter };
        delete plain.macro;
        return plain;
      }),
    };
  }),
  beginHistory: () => set((state) => historyBeforeChange(state)),
  undo: () => set((state) => {
    const previous = state.historyPast.at(-1);
    if (!previous) return { ...state, lastParameterEdit: null };
    return {
      ...restored(previous, state),
      historyPast: state.historyPast.slice(0, -1),
      historyFuture: [snapshot(state), ...state.historyFuture].slice(0, HISTORY_LIMIT),
      lastParameterEdit: null,
      dirty: true,
    };
  }),
  redo: () => set((state) => {
    const next = state.historyFuture[0];
    if (!next) return { ...state, lastParameterEdit: null };
    return {
      ...restored(next, state),
      historyPast: [...state.historyPast, snapshot(state)].slice(-HISTORY_LIMIT),
      historyFuture: state.historyFuture.slice(1),
      lastParameterEdit: null,
      dirty: true,
    };
  }),
  copyNodes: (ids) => set((state) => {
    const selected = state.nodes.filter((node) => ids.includes(node.id));
    if (!selected.length) return { clipboard: null };
    const selectedIds = new Set(selected.map((node) => node.id));
    const clipboard: GraphClipboard = structuredClone({
      nodes: selected,
      edges: state.edges.filter((edge) => selectedIds.has(edge.source) && selectedIds.has(edge.target)),
      timeline: state.timeline.filter((event) => selectedIds.has(event.nodeId)),
      chapters: state.chapters.filter((chapter) => chapter.macro && chapter.nodeIds.every((id) => selectedIds.has(id))),
    });
    return { clipboard };
  }),
  pasteNodes: () => set((state) => {
    const clipboard = state.clipboard;
    if (!clipboard?.nodes.length) return state;
    const idMap = new Map(clipboard.nodes.map((node) => [node.id, nextNodeId()]));
    const offset = pasteOffset(clipboard.nodes, state.nodes, state.chapters);
    const present = new Set(state.nodes.map((node) => node.id));
    const nodes = clipboard.nodes.map((node, index) => ({
      ...withBindings(structuredClone(node), remapBindings(node.data.bindings, idMap, bindingSources(node).every((id) => present.has(id) || idMap.has(id)))),
      id: idMap.get(node.id)!,
      position: { x: node.position.x + offset.x, y: node.position.y + offset.y },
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
    const copies = clipboard.chapters.map((chapter): Chapter => ({
      ...structuredClone(chapter), id: crypto.randomUUID().slice(0, 8), nodeIds: chapter.nodeIds.map((id) => idMap.get(id)!), macro: remapMacro(chapter.macro!, idMap),
    }));
    return {
      ...historyBeforeChange(state),
      nodes: [...state.nodes.map((node) => ({ ...node, selected: false })), ...nodes],
      edges: [...state.edges, ...edges],
      timeline: [...state.timeline, ...timeline],
      chapters: copies.length ? [...state.chapters, ...copies] : state.chapters,
      folded: copies.length ? new Set([...state.folded, ...copies.map((chapter) => chapter.id)]) : state.folded,
      selectedNodeId: nodes[0]?.id ?? null,
      pasteCount: state.pasteCount + 1,
      dirty: true,
    };
  }),
  duplicateNodes: (ids) => {
    get().copyNodes(ids);
    get().pasteNodes();
  },
  addNode: (component, position) => get().insertBlock(component, position),
  addConnectedNode: (component, position, link) => get().insertBlock(component, position, { links: [link], select: link.select }),
  insertBlock: (component, position, { links = [], start, duration, parameters, select = true, follow } = {}) => {
    const id = nextNodeId();
    const node = buildStudioNode(component, id, position, undefined, select);
    if (parameters) node.data = { ...node.data, parameters: { ...node.data.parameters, ...parameters } };
    const following = follow?.(node);
    set((state) => {
      const others = following ? state.nodes.map((entry) => entry.id === following.nodeId ? withBindings(entry, patchBindings(entry.data.bindings, following.bindings)) : entry) : state.nodes;
      const nodes = [...(select ? others.map((entry) => ({ ...entry, selected: false })) : others), node];
      const edges = links.reduce((all, link) => addEdge({
        ...(link.handleType === 'source'
          ? { source: link.nodeId, sourceHandle: link.handleId, target: id, targetHandle: link.portId }
          : { source: id, sourceHandle: link.portId, target: link.nodeId, targetHandle: link.handleId }),
        id: crypto.randomUUID(), type: 'smoothstep', animated: true,
      }, all), state.edges);
      const event = makeTimelineEvent(id, state.timeline);
      const scheduled = isTimelineAnimation(component)
        ? [...state.timeline, { ...event, start: start ?? event.start, duration: duration ?? event.duration }] : state.timeline;
      const timeline = links.length ? regroupTimeline({ ...state, timeline: scheduled }, nodes, edges) : scheduled;
      // A block added to another one's wire belongs to the same chapter.
      const chapter = links.length ? chapterByNode(state.chapters).get(links[0].nodeId) : undefined;
      const chapters = chapter ? moveToChapter(state.chapters, [id], chapter.id) : state.chapters;
      return { ...historyBeforeChange(state), nodes, edges, timeline, chapters, selectedNodeId: select ? id : state.selectedNodeId, dirty: true };
    });
    return id;
  },
  selectAll: () => set((state) => {
    if (!state.nodes.length) return state;
    return { nodes: state.nodes.map((node) => (node.selected ? node : { ...node, selected: true })), selectedNodeId: state.selectedNodeId ?? state.nodes[0].id };
  }),
  setBypass: (nodeIds, bypass) => set((state) => {
    const ids = new Set(nodeIds);
    if (!state.nodes.some((node) => ids.has(node.id) && (node.data.bypass ?? null) !== bypass)) return state;
    return {
      ...historyBeforeChange(state),
      nodes: state.nodes.map((node) => {
        if (!ids.has(node.id) || (node.data.bypass ?? null) === bypass) return node;
        const data = { ...node.data };
        delete data.bypass;
        return { ...node, data: bypass ? { ...data, bypass } : data };
      }),
      dirty: true,
    };
  }),
  moveNodes: (positions) => set((state) => {
    const moved = (node: StudioNode) => {
      const to = positions.get(node.id);
      return to && (to.x !== node.position.x || to.y !== node.position.y) ? to : null;
    };
    if (!state.nodes.some(moved)) return state;
    return {
      ...historyBeforeChange(state),
      nodes: state.nodes.map((node) => { const to = moved(node); return to ? { ...node, position: to } : node; }),
      layoutCount: state.layoutCount + 1,
      dirty: true,
    };
  }),
  updateParameter: (nodeId, name, value) => set((state) => {
    const node = state.nodes.find((entry) => entry.id === nodeId);
    if (!node || deepEqual(node.data.parameters[name], value)) return state;
    return {
      ...historyBeforeChange(state, `${nodeId}::${name}`),
      nodes: state.nodes.map((entry) => entry.id === nodeId
        ? { ...entry, data: { ...entry.data, parameters: { ...entry.data.parameters, [name]: value } } }
        : entry),
      dirty: true,
    };
  }),
  updateParameters: (nodeId, patch) => set((state) => {
    const node = state.nodes.find((entry) => entry.id === nodeId);
    if (!node) return state;
    const changed = Object.entries(patch).filter(([name, value]) => !deepEqual(node.data.parameters[name], value));
    if (!changed.length) return state;
    return {
      ...historyBeforeChange(state),
      nodes: state.nodes.map((entry) => entry.id === nodeId
        ? { ...entry, data: { ...entry.data, parameters: { ...entry.data.parameters, ...Object.fromEntries(changed) } } }
        : entry),
      dirty: true,
    };
  }),
  changeBlocks: (changes, mergeKey) => set((state) => {
    let touched = false;
    const nodes = state.nodes.map((node) => {
      const change = changes.get(node.id);
      if (!change) return node;
      const parameters = { ...node.data.parameters, ...change.parameters };
      const placement = change.placement === undefined ? node.data.placement : cleanPlacement(change.placement);
      const bindings = change.bindings ? patchBindings(node.data.bindings, change.bindings) : node.data.bindings;
      if (deepEqual(parameters, node.data.parameters) && deepEqual(placement, node.data.placement) && deepEqual(bindings, node.data.bindings)) return node;
      touched = true;
      const data = { ...node.data, parameters };
      delete data.placement;
      return withBindings({ ...node, data: placement ? { ...data, placement } : data }, bindings);
    });
    if (!touched) return state;
    return { ...historyBeforeChange(state, mergeKey && `change:${mergeKey}`), nodes, dirty: true };
  }),
  connect: (connection) => get().setEdges(addEdge({ ...connection, id: crypto.randomUUID(), type: 'smoothstep', animated: true }, get().edges)),
  removeNodes: (ids, edgeIds = []) => set((state) => {
    const removedEdgeIds = new Set(edgeIds);
    if (!state.nodes.some((node) => ids.includes(node.id)) && !state.edges.some((edge) => removedEdgeIds.has(edge.id))) return state;
    const nodes = dropBindingsTo(state.nodes.filter((node) => !ids.includes(node.id)), new Set(ids));
    // One history entry covers the nodes and every connection removed with them.
    const edges = state.edges.filter((edge) => !removedEdgeIds.has(edge.id) && !ids.includes(edge.source) && !ids.includes(edge.target));
    return {
      ...historyBeforeChange(state),
      nodes,
      edges,
      timeline: regroupTimeline(state, nodes, edges).filter((event) => !ids.includes(event.nodeId)),
      chapters: pruneChapters(state.chapters, new Set(nodes.map((node) => node.id))),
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
      audioTracks: project.audioTracks ?? [],
      chapters: project.chapters ?? [],
      rendererConfig: project.scene,
      createdAt: project.createdAt,
      updatedAt: project.updatedAt,
    } satisfies SceneDocument];
    const active = scenes.find((scene) => scene.id === project.activeSceneId) ?? scenes[0];
    const scene = { ...defaultScene, ...active.rendererConfig };
    const timeline = active.timeline ?? [];
    const audioTracks = active.audioTracks ?? project.audioTracks ?? [];
    const chapters = pruneChapters(active.chapters ?? project.chapters ?? [], new Set(active.graph.nodes.map((node) => node.id)));
    const normalized: ProjectDocument = {
      ...project,
      scenes,
      activeSceneId: active.id,
      graph: active.graph,
      timeline,
      audioTracks,
      chapters,
      scene,
    };
    const componentMap = componentMapFor(get().components);
    const nodes: StudioNode[] = active.graph.nodes.map((node) => {
      const component = componentMap.get(node.componentId);
      if (!component) throw new Error(`This project uses an unavailable component: ${node.componentId}`);
      return buildStudioNode(
        component,
        node.id,
        { x: node.position?.x ?? 0, y: node.position?.y ?? 0 },
        node.parameters ?? {},
        undefined,
        node,
      );
    });
    const edges: StudioEdge[] = (active.graph.edges ?? []).map((edge) => ({
      ...edge,
      sourceHandle: edge.sourceHandle ?? 'object',
      targetHandle: edge.targetHandle ?? 'object',
      type: 'smoothstep',
      animated: true,
    }));
    set({
      nodes,
      edges,
      timeline,
      audioTracks,
      chapters,
      scene,
      project: normalized,
      dirty: false,
      graphLoads: get().graphLoads + 1,
      selectedNodeId: null,
      historyPast: [],
      historyFuture: [],
      lastParameterEdit: null,
      clipboard: null,
      pasteCount: 0,
      selectedMacroId: null,
      folded: new Set(chapters.filter((chapter) => chapter.macro).map((chapter) => chapter.id)),
    });
  },
  applyGeneratedGraph: (graph, timeline, scene) => {
    const componentMap = componentMapFor(get().components);
    const nodes: StudioNode[] = graph.nodes.map((node) => {
      const component = componentMap.get(node.componentId);
      if (!component) throw new Error(`Generated graph uses an unavailable component: ${node.componentId}`);
      return buildStudioNode(component, node.id, node.position, node.parameters, undefined, node);
    });
    const edges: StudioEdge[] = graph.edges.map((edge) => ({ ...edge, type: 'smoothstep', animated: true }));
    const previous = get();
    const previousNodeIds = new Set(previous.nodes.map((node) => node.id));
    // Select the first added node; otherwise keep the user's selection if that node survived the edit.
    const kept = previous.selectedNodeId && nodes.some((node) => node.id === previous.selectedNodeId) ? previous.selectedNodeId : null;
    const selectedNodeId = nodes.find((node) => !previousNodeIds.has(node.id))?.id ?? kept;
    const selectedNodes = nodes.map((node) => node.id === selectedNodeId ? { ...node, selected: true } : node);
    set((state) => ({
      ...historyBeforeChange(state),
      nodes: selectedNodes,
      edges,
      timeline,
      chapters: pruneChapters(state.chapters, new Set(nodes.map((node) => node.id))),
      scene: scene ?? state.scene,
      selectedNodeId,
      dirty: true,
    }));
  },
  insertGraphTemplate: (graph, templateTimeline, macro) => {
    const state = get();
    const componentMap = componentMapFor(state.components);
    const missing = graph.nodes.find((node) => !componentMap.has(node.componentId));
    if (missing) throw new Error(`Saved graph uses an unavailable component: ${missing.componentId}`);
    if (!graph.nodes.length) return null;
    const currentHasSceneSettings = state.nodes.some((node) => node.data.category === 'Scene');
    const templateHasSceneSettings = graph.nodes.some((node) => componentMap.get(node.componentId)?.category === 'Scene');
    if (currentHasSceneSettings && templateHasSceneSettings) {
      throw new Error('This saved graph contains scene settings. Insert it into a scene without existing scene settings.');
    }

    const instance = crypto.randomUUID().slice(0, 8);
    const idMap = new Map(graph.nodes.map((node) => [node.id, macro ? innerId(instance, node.id) : nextNodeId()]));
    if (
      graph.edges.some((edge) => !idMap.has(edge.source) || !idMap.has(edge.target))
      || templateTimeline.some((event) => !idMap.has(event.nodeId))
    ) {
      throw new Error('This saved graph contains a connection or timeline event with a missing node.');
    }
    const free = 72 + (state.nodes.length % 5) * 28;
    // A reusable block goes where its closed frame is clear of what is there.
    const boxes = graph.nodes.map((node) => ({ ...node.position, ...blockSize(componentMap.get(node.componentId)!) }));
    const clear = macro && state.nodes.length ? clearOffset(boxes, state.nodes.map((node) => ({ ...node.position, ...blockSize(node.data) }))) : null;
    const offset = clear ?? { x: free, y: free };
    const nodes: StudioNode[] = graph.nodes.map((node, index) => {
      const component = componentMap.get(node.componentId)!;
      return buildStudioNode(
        component,
        idMap.get(node.id)!,
        { x: node.position.x + offset.x, y: node.position.y + offset.y },
        structuredClone(node.parameters),
        index === 0 && !macro,
        { ...node, bindings: remapBindings(node.bindings, idMap, false) },
      );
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
      selectedNodeId: macro ? null : firstNodeId,
      ...(macro ? {
        chapters: [...current.chapters, { id: instance, name: macro.name.slice(0, 120), color: nextChapterColor(current.chapters), nodeIds: nodes.map((node) => node.id), macro: remapMacro(macro.definition, idMap) }],
        folded: new Set([...current.folded, instance]), selectedMacroId: instance, layoutCount: current.layoutCount + 1,
      } : {}),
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
      audioTracks: nextScene.audioTracks ?? [],
      chapters: nextScene.chapters ?? [],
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
    audioTracks: state.audioTracks,
    chapters: state.chapters,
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
    audioTracks: state.audioTracks,
    chapters: state.chapters,
    scene: state.scene,
    scenes,
    activeSceneId: sceneId,
    assets: project?.assets ?? [],
    sourceVersion: project?.sourceVersion ?? '1.0.0',
    createdAt: project?.createdAt ?? now,
    updatedAt: now,
    ...(project?.savedAt ? { savedAt: project.savedAt } : {}),
  };
}
