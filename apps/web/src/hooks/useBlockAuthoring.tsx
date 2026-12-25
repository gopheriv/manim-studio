import { useCallback, useEffect, useMemo, useState, type ReactNode, type RefObject } from 'react';
import { useReactFlow } from '@xyflow/react';
import { cursorAfter, placeBeside, planTime, sceneEnd, smartLinks, staggerAll } from '../authoring';
import { api } from '../api';
import type { BlockActions } from '../blockActions';
import { noteBlockUse } from '../blockLibrary';
import { BlockMenu, type OpenBlockMenu } from '../components/canvas/BlockMenu';
import { QuickAdd } from '../components/canvas/QuickAdd';
import { MacroDialog, type MacroRequest } from '../components/library/MacroDialog';
import { chooseNodeScreenPosition } from '../nodePlacement';
import type { HealthFix, SceneStart } from '../sceneHealth';
import { getComponentById, useStudio, type NodeLink } from '../store';
import { followEdges } from '../bindings';
import { tidyGraph } from '../tidyGraph';
import type { ComponentDefinition, FormulaEngine, RenderBackend, StudioNode, ValidationIssue } from '../types';
import { apiGraph } from '../workspace/projectDocuments';
import type { WorkspaceMessage } from '../workspace/types';

const undo = () => useStudio.getState().undo();

/** Adding, wiring, scheduling and muting blocks. Every action here is one undo step. */
export function useBlockAuthoring({ components, flowCanvasRef, getTime, seek, isPlaying, texMissing, pickedIds, setMessage, focusIssue, deleteBlocks, saveMacro, setFormulas, setBackend }: {
  components: ComponentDefinition[];
  flowCanvasRef: RefObject<HTMLDivElement | null>;
  getTime: () => number;
  seek: (time: number) => void;
  isPlaying: () => boolean;
  texMissing: boolean;
  pickedIds: () => string[];
  setMessage: (message: WorkspaceMessage | null) => void;
  focusIssue: (issue: ValidationIssue) => void;
  deleteBlocks: (ids: string[]) => void;
  /** Keeps a reusable block of the scene in the library. */
  saveMacro: (chapterId: string) => void;
  setFormulas: (formulas: FormulaEngine) => void;
  setBackend: (backend: RenderBackend) => void;
}) {
  const { screenToFlowPosition, getZoom } = useReactFlow();
  const [menu, setMenu] = useState<OpenBlockMenu | null>(null);
  const [quickAddOpen, setQuickAddOpen] = useState(false);
  const [cursor, setCursor] = useState<{ to: number } | null>(null);
  // After the scene has its new length, which limits where the cursor can go.
  useEffect(() => { if (cursor) seek(cursor.to); }, [cursor, seek]);
  const [macro, setMacro] = useState<MacroRequest | null>(null);

  const freePlace = useCallback(() => {
    const canvas = flowCanvasRef.current;
    const pane = canvas?.querySelector<HTMLElement>('.react-flow__pane');
    if (!canvas || !pane) return { x: 24, y: 24 };
    return screenToFlowPosition(chooseNodeScreenPosition(pane.getBoundingClientRect(),
      Array.from(canvas.querySelectorAll<HTMLElement>('.react-flow__node'), (node) => node.getBoundingClientRect()),
      Array.from(canvas.querySelectorAll<HTMLElement>('.react-flow__minimap, .g-tools'), (panel) => panel.getBoundingClientRect()), getZoom()));
  }, [flowCanvasRef, getZoom, screenToFlowPosition]);

  /** Adds a block, wired to `onto` (the selected blocks) where it fits. */
  const insert = useCallback((component: ComponentDefinition, options: { onto?: StudioNode[]; links?: NodeLink[]; select?: boolean } = {}) => {
    const state = useStudio.getState();
    const picked = new Set(pickedIds());
    const onto = options.onto ?? state.nodes.filter((node) => picked.has(node.id));
    const links = options.links ?? smartLinks(component, onto, state.nodes, state.edges);
    const time = planTime(component, links, state, getTime());
    const id = state.insertBlock(component, placeBeside(component, links, state) ?? freePlace(), { links, ...time, select: options.select });
    noteBlockUse(component.id);
    // Without this the stage would stay at a moment before the new animation, and look as if nothing had happened.
    const to = isPlaying() ? null : cursorAfter(component, id, state.timeline, useStudio.getState().timeline);
    if (to !== null) setCursor({ to });
    if (links.length) {
      const onto = links.length === 1 ? state.nodes.find((node) => node.id === links[0].nodeId)?.data.name : `${links.length} blocks`;
      setMessage({ kind: 'success', text: `Added ${component.name} to ${onto}${time.start === undefined ? '' : ` at ${time.start.toFixed(2)} s`}`, action: { label: 'Undo', run: undo } });
    }
    return id;
  }, [freePlace, getTime, isPlaying, pickedIds, setMessage]);

  const addById = useCallback((id: string) => {
    const component = getComponentById(components, id);
    if (component) insert(component);
  }, [components, insert]);

  const animate = useCallback((nodeId: string, componentId: string, target?: string) => {
    const component = getComponentById(components, componentId);
    const state = useStudio.getState();
    const node = state.nodes.find((item) => item.id === nodeId);
    if (!component || !node) return;
    const links = smartLinks(component, [node], state.nodes, state.edges);
    const other = state.nodes.find((item) => item.id === target);
    const output = other?.data.outputs.find((port) => port.type === 'mobject');
    if (other && output) links.push({ nodeId: other.id, handleId: output.id, handleType: 'source', portId: 'target' });
    insert(component, { links, select: false });
  }, [components, insert]);

  const setBypass = useCallback((ids: string[], mark: 'mute' | 'solo') => {
    const state = useStudio.getState();
    const all = state.nodes.filter((node) => ids.includes(node.id));
    if (all.length) state.setBypass(ids, all.every((node) => node.data.bypass === mark) ? null : mark);
  }, []);

  const tidy = useCallback(() => {
    const state = useStudio.getState();
    const before = state.historyPast.length;
    state.moveNodes(tidyGraph(state.nodes, [...state.edges, ...followEdges(state.nodes)], state.chapters, state.timeline));
    const moved = useStudio.getState().historyPast.length !== before;
    setMessage(moved ? { kind: 'success', text: 'Tidied the graph', action: { label: 'Undo', run: undo } } : { kind: 'success', text: 'The graph is already tidy' });
  }, [setMessage]);

  const fix = useCallback((action: HealthFix) => {
    const state = useStudio.getState();
    if (action.kind === 'show') animate(action.nodeId, action.componentId);
    else if (action.kind === 'add') {
      const component = getComponentById(components, action.componentId);
      if (component) insert(component, { links: [{ nodeId: action.to, handleId: action.portId, handleType: 'target', portId: action.outputId }], select: false });
    }
    else if (action.kind === 'schedule') {
      const start = action.at === 'end' ? sceneEnd(state.timeline) : Math.round(getTime() * 100) / 100;
      state.setTimeline([...state.timeline, { id: crypto.randomUUID(), nodeId: action.nodeId, start, duration: 1, easing: 'linear' }]);
    } else if (action.kind === 'port') focusIssue({ code: 'port.required', message: '', nodeId: action.nodeId, portId: action.portId });
    else if (action.kind === 'connect') state.connect({ source: action.from, sourceHandle: action.sourceHandle, target: action.to, targetHandle: action.targetHandle });
    else if (action.kind === 'jump') focusIssue(action.issue);
    else if (action.kind === 'formulas') setFormulas('builtin');
    else if (action.kind === 'backend') setBackend(action.backend);
    else if (action.kind === 'unmute') state.setBypass(state.nodes.map((node) => node.id), null);
    else {
      const { timeline } = state;
      const graph = apiGraph(state.nodes, state.edges);
      const check = async (events: typeof timeline) => (await api.validate(graph, events)).issues;
      void check(timeline).then((issues) => staggerAll(timeline, issues, check)).then((events) => {
        // An edit made while this was worked out wins.
        if (useStudio.getState().timeline !== timeline) return;
        if (events) state.setTimeline(events);
        setMessage(events ? { kind: 'success', text: 'Moved the overlapping animations apart', action: { label: 'Undo', run: undo } }
          : { kind: 'error', text: 'These animations cannot be moved apart automatically. Change them on the timeline.' });
      }).catch(() => setMessage({ kind: 'error', text: 'The scene could not be checked. Try again.' }));
    }
  }, [animate, components, focusIssue, getTime, insert, setBackend, setFormulas, setMessage]);

  /** The step the stage offers. A graph is shown together with the axes it is drawn on. */
  const start = useCallback(({ fix: step }: SceneStart) => {
    if (step?.kind === 'show') {
      const { nodes, edges } = useStudio.getState();
      for (const edge of edges) {
        const axes = edge.target === step.nodeId ? nodes.find((node) => node.id === edge.source) : undefined;
        if (axes?.data.outputs.some((port) => port.capabilities?.includes('coordinate_system'))) animate(axes.id, 'animation.create');
      }
    }
    if (step) fix(step);
  }, [animate, fix]);

  const actions = useMemo<BlockActions>(() => ({ animate, openMenu: (nodeId, at, only) => setMenu({ nodeId, at, only }), makeMacro: (nodeIds, chapterId) => setMacro({ nodeIds, chapterId }), texMissing }), [animate, texMissing]);
  const closeMenu = useCallback(() => setMenu(null), []);
  const closeQuickAdd = useCallback(() => setQuickAddOpen(false), []);
  const overlays: ReactNode = <>
    {menu && <BlockMenu open={menu} animate={animate} onMacro={actions.makeMacro} onBypass={setBypass} onDelete={deleteBlocks} onClose={closeMenu} />}
    {macro && <MacroDialog request={macro} onClose={() => setMacro(null)} onDone={(name, definition, save) => {
      setMacro(null);
      const id = useStudio.getState().makeMacro(macro.nodeIds, name, definition, macro.chapterId);
      if (id && save) saveMacro(id);
      else if (id && !macro.chapterId) setMessage({ kind: 'success', text: `Made ${name} from ${macro.nodeIds.length} blocks`, action: { label: 'Undo', run: undo } });
    }} />}
    {quickAddOpen && <QuickAdd components={components} texMissing={texMissing} onPick={insert} onClose={closeQuickAdd} />}
  </>;

  return { actions, addById, fix, start, overlays, setBypass, tidy, openQuickAdd: useCallback(() => setQuickAddOpen(true), []) };
}
