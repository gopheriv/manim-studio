import { memo, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, type DragEvent } from 'react';
import { applyEdgeChanges, applyNodeChanges, getNodesBounds, getViewportForBounds, MiniMap, Panel, ReactFlow, useReactFlow, useStore, useViewport, type Connection, type EdgeChange, type FinalConnectionState, type Node, type NodeChange, type ReactFlowState } from '@xyflow/react';
import { Minus, Plus } from 'lucide-react';
import ChapterFrame, { ChapterFold, ChapterRender } from './ChapterFrame';
import StudioNodeView from './StudioNodeView';
import WireEdge from './WireEdge';
import { useBlockActions } from '../../blockActions';
import { useStudio } from '../../store';
import type { Chapter, ComponentDefinition, StudioEdge, StudioNode, TimeRange } from '../../types';
import { canConnect } from '../../connectionValidation';
import { accentColor } from '../../blockVisuals';
import { blockSize, fitViewOptions, minimapSize } from '../../canvasLayout';
import { isNearAnyBlock, pendingLinkFor, type BlockSuggestion, type PendingLink } from '../../connectionSuggestions';
import { followEdges } from '../../bindings';
import { chapterNodeId, dropTargets, edgeView, graphView, isChapterNode, type ChapterNode } from '../../graphView';
import { activeState } from '../../live/active';
import { useLive, useLiveText } from '../../live/LiveContext';
import { innerHandle } from '../../macros';
import { ConnectMenu } from './ConnectMenu';

const nodeTypes = { studio: StudioNodeView, chapter: ChapterFrame };
const edgeTypes = { wire: WireEdge };
const EMPTY: ReadonlySet<string> = new Set();
/** Below this a block's name cannot be read. */
const READABLE_ZOOM = 0.6;
const glide = () => window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 0 : 300;

/** Whether the whole graph is already framed, so that Fit would not move it. */
function isFitted({ nodeLookup, width, height, minZoom, transform }: ReactFlowState, options: ReturnType<typeof fitViewOptions>): boolean {
  const shown = [...nodeLookup.values()].filter((node) => !node.hidden && node.measured.width && node.measured.height);
  if (!shown.length) return true;
  const { x, y, zoom } = getViewportForBounds(getNodesBounds(shown, { nodeLookup }), width, height, minZoom, options.maxZoom, options.padding);
  return Math.abs(x - transform[0]) < 1 && Math.abs(y - transform[1]) < 1 && Math.abs(zoom - transform[2]) < 0.002;
}

function GraphTools({ fitOptions, minimapWidth, blockCount, chapterCount, allFolded, selectedCount, onFoldAll, onFit, onNewChapter, onMakeBlock, onTidy }: {
  fitOptions: ReturnType<typeof fitViewOptions>; minimapWidth: number; blockCount: number; chapterCount: number; allFolded: boolean; selectedCount: number; onFoldAll: () => void; onFit: () => void; onNewChapter: () => void; onMakeBlock: () => void; onTidy: () => void;
}) {
  const { zoomIn, zoomOut } = useReactFlow();
  const { zoom } = useViewport();
  const fitted = useStore((state) => isFitted(state, fitOptions));
  return <Panel position="bottom-right" className="g-tools" style={minimapWidth ? { maxWidth: `calc(100% - ${minimapWidth + 32}px)` } : undefined}>
    {selectedCount > 1 && <button type="button" className="btn slim" onClick={onNewChapter}>New chapter</button>}
    {selectedCount > 1 && <button type="button" className="btn slim" title="Use the selected blocks as one block, here and in other scenes" onClick={onMakeBlock}>Make block</button>}
    {chapterCount > 0 && <button type="button" className="btn slim" onClick={onFoldAll}>{allFolded ? 'Expand chapters' : 'Collapse chapters'}</button>}
    {blockCount > 1 && <button type="button" className="btn slim" title="Lay the blocks out from left to right (Shift+T)" onClick={onTidy}>Tidy layout</button>}
    <div className="g-zoom">
      <button type="button" className="icon" aria-label="Zoom out" title="Zoom out" onClick={() => void zoomOut()}><Minus size={14} /></button>
      <span className="mono">{Math.round(zoom * 100)}%</span>
      <button type="button" className="icon" aria-label="Zoom in" title="Zoom in" onClick={() => void zoomIn()}><Plus size={14} /></button>
      <button type="button" className="btn slim" disabled={fitted} onClick={onFit}>Fit</button>
    </div>
  </Panel>;
}

/** Which blocks are in the picture at the time cursor: how many, a filter that dims the others, and a jump to them. */
function ActiveBlocks({ on, chapters, folded, onFlip, onShow }: { on: boolean; chapters: Chapter[]; folded: ReadonlySet<string>; onFlip: (on: boolean) => void; onShow: (ids: string[]) => void }) {
  const live = useLive();
  const ids = useLiveText((time) => [...(live?.active ?? [])].filter(([, spans]) => activeState(spans, time)).map(([id]) => id).join('|'));
  const shown = ids ? ids.split('|') : [];
  const drawn = () => [...new Set(shown.map((id) => {
    const closed = chapters.find((chapter) => folded.has(chapter.id) && chapter.nodeIds.includes(id));
    return closed ? chapterNodeId(closed.id) : id;
  }))];
  return <Panel position="top-right" className="g-tools">
    <button type="button" className={`btn slim${on ? ' on' : ''}`} aria-pressed={on} disabled={!on && !shown.length} title={on ? 'Show all blocks again' : 'Go to the blocks that run or are in the picture now, and dim the others'}
      onClick={() => { onFlip(!on); if (!on) onShow(drawn()); }}>Active at playhead <span className="mono active-count">{shown.length}</span></button>
  </Panel>;
}

/** A wire at a port of a closed reusable block belongs to the block inside. */
function innerConnection<T extends Connection | StudioEdge>(connection: T): T {
  const [from, to] = [innerHandle(connection.sourceHandle), innerHandle(connection.targetHandle)];
  return !from && !to ? connection : { ...connection, ...(from ? { source: from.nodeId, sourceHandle: from.handle } : {}), ...(to ? { target: to.nodeId, targetHandle: to.handle } : {}) };
}

export const GraphCanvas = memo(function GraphCanvas({ components, showMinimap, onSelect, onRemove, onRenderPart, onTidy, canvasRef }: {
  components: ComponentDefinition[]; showMinimap: boolean; onSelect: (id: string | null) => void; onRemove: (ids: string[], edgeIds: string[]) => void;
  /** Renders only some seconds of the scene; null while nothing can be rendered. */
  onRenderPart: ((part: TimeRange) => void) | null;
  onTidy: () => void;
  canvasRef: { current: HTMLDivElement | null };
}) {
  const nodes = useStudio((state) => state.nodes);
  const chapters = useStudio((state) => state.chapters);
  const timeline = useStudio((state) => state.timeline);
  const addChapter = useStudio((state) => state.addChapter);
  const assignChapter = useStudio((state) => state.assignChapter);
  const folded = useStudio((state) => state.folded);
  const setFolded = useStudio((state) => state.setFolded);
  const selectMacro = useStudio((state) => state.selectMacro);
  const [dragging, setDragging] = useState<ReadonlySet<string>>(EMPTY);
  const edges = useStudio((state) => state.edges);
  const setNodes = useStudio((state) => state.setNodes);
  const setEdges = useStudio((state) => state.setEdges);
  const connect = useStudio((state) => state.connect);
  const addNode = useStudio((state) => state.addNode);
  const beginHistory = useStudio((state) => state.beginHistory);
  const addConnectedNode = useStudio((state) => state.addConnectedNode);
  const [connectMenu, setConnectMenu] = useState<{ pending: PendingLink; left: number; top: number; position: { x: number; y: number } } | null>(null);
  const { fitView, flowToScreenPosition, getInternalNode, getZoom, screenToFlowPosition, setCenter } = useReactFlow();
  // The minimap hides when the canvas is small, so in a small window it does not cover the graph.
  const [canvasSize, setCanvasSize] = useState<{ width: number; height: number } | null>(null);
  useLayoutEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const measure = () => {
      const { width, height } = canvas.getBoundingClientRect();
      setCanvasSize((current) => current?.width === width && current.height === height ? current : { width, height });
    };
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(canvas);
    return () => observer.disconnect();
  }, [canvasRef]);
  const minimap = showMinimap && canvasSize ? minimapSize(canvasSize.width, canvasSize.height) : null;
  const fitOptions = useMemo(() => fitViewOptions(minimap), [minimap]);
  const fitOptionsRef = useRef(fitOptions);
  useLayoutEffect(() => { fitOptionsRef.current = fitOptions; }, [fitOptions]);
  const view = useMemo(() => graphView(nodes, chapters, timeline, folded, dragging), [chapters, dragging, folded, nodes, timeline]);
  const viewEdges = useMemo(() => edgeView([...edges, ...followEdges(nodes)], chapters, folded), [chapters, edges, folded, nodes]);
  const lift = useRef(view.lift);
  const viewNodes = useRef(view.nodes);
  useLayoutEffect(() => { lift.current = view.lift; viewNodes.current = view.nodes; }, [view]);

  // The whole graph stays in view until the user pans or zooms; a newly loaded graph is always framed.
  const framed = useRef(true);
  const graphLoads = useStudio((state) => state.graphLoads);
  const loadsSeen = useRef(graphLoads);
  const foldKey = [...folded].join('|');
  const { width: canvasWidth = 0, height: canvasHeight = 0 } = canvasSize ?? {};
  useEffect(() => {
    if (loadsSeen.current !== graphLoads) { loadsSeen.current = graphLoads; framed.current = true; }
    if (!framed.current || canvasWidth < 40 || canvasHeight < 40) return;
    const frame = window.requestAnimationFrame(() => void fitView(fitOptionsRef.current));
    return () => window.cancelAnimationFrame(frame);
  }, [canvasHeight, canvasWidth, fitView, foldKey, graphLoads, minimap]);
  const fit = useCallback(() => { framed.current = true; void fitView(fitOptionsRef.current); }, [fitView]);

  // Copies can land beside the part of the graph on screen, so they are brought into view.
  const pasteCount = useStudio((state) => state.pasteCount);
  const pastesSeen = useRef(pasteCount);
  useEffect(() => {
    if (pastesSeen.current === pasteCount) return;
    pastesSeen.current = pasteCount;
    const copy = pasteCount ? useStudio.getState().nodes.find((node) => node.selected) : undefined;
    const canvas = canvasRef.current?.getBoundingClientRect();
    if (!copy || !canvas) return;
    if (framed.current) { fit(); return; }
    const { width, height } = blockSize(copy.data);
    const from = flowToScreenPosition(copy.position);
    const to = flowToScreenPosition({ x: copy.position.x + width, y: copy.position.y + height });
    if (from.x >= canvas.left && from.y >= canvas.top && to.x <= canvas.right && to.y <= canvas.bottom) return;
    void setCenter(copy.position.x + width / 2, copy.position.y + height / 2, { zoom: getZoom() });
  }, [canvasRef, fit, flowToScreenPosition, getZoom, pasteCount, setCenter]);

  const layoutCount = useStudio((state) => state.layoutCount);
  const layoutsSeen = useRef(layoutCount);
  useEffect(() => {
    if (layoutsSeen.current === layoutCount) return;
    layoutsSeen.current = layoutCount;
    const frame = window.requestAnimationFrame(fit);
    return () => window.cancelAnimationFrame(frame);
  }, [fit, layoutCount]);
  const actions = useBlockActions();

  // A block chosen on the stage, the timeline or in a message is brought into view, once its chapter has opened.
  const revealed = useStudio((state) => state.revealed);
  const revealsSeen = useRef(revealed?.count);
  useEffect(() => {
    if (!revealed || revealsSeen.current === revealed.count) return;
    revealsSeen.current = revealed.count;
    let frame = 0;
    const look = (tries: number) => {
      const node = getInternalNode(revealed.nodeId);
      const canvas = canvasRef.current?.getBoundingClientRect();
      if (!canvas) return;
      if (!node?.measured.width || !node.measured.height) { if (tries) frame = window.requestAnimationFrame(() => look(tries - 1)); return; }
      const { x, y } = node.internals.positionAbsolute;
      const from = flowToScreenPosition({ x, y });
      const to = flowToScreenPosition({ x: x + node.measured.width, y: y + node.measured.height });
      const zoom = getZoom();
      if (zoom >= READABLE_ZOOM && from.x >= canvas.left && from.y >= canvas.top && to.x <= canvas.right && to.y <= canvas.bottom) return;
      framed.current = false;
      void setCenter(x + node.measured.width / 2, y + node.measured.height / 2, { zoom: Math.max(zoom, READABLE_ZOOM), duration: glide() });
    };
    // Two frames: one for the chapter to open, one for the graph to be framed again.
    frame = window.requestAnimationFrame(() => { frame = window.requestAnimationFrame(() => look(10)); });
    return () => window.cancelAnimationFrame(frame);
  }, [canvasRef, flowToScreenPosition, getInternalNode, getZoom, revealed, setCenter]);

  const [onlyActive, setOnlyActive] = useState(false);
  const showActive = useCallback((ids: string[]) => {
    framed.current = false;
    void fitView({ ...fitOptionsRef.current, nodes: ids.map((id) => ({ id })), maxZoom: 1, duration: glide() });
  }, [fitView]);

  const flipChapter = useCallback((id: string) => setFolded((current) => {
    const next = new Set(current);
    if (!next.delete(id)) next.add(id);
    return next;
  }), [setFolded]);
  const allFolded = chapters.length > 0 && chapters.every((chapter) => folded.has(chapter.id));
  // A block chosen on the stage or timeline must be visible here, so its chapter opens.
  const selectedNodeId = useStudio((state) => state.selectedNodeId);
  useEffect(() => {
    const own = useStudio.getState().chapters.find((chapter) => selectedNodeId !== null && chapter.nodeIds.includes(selectedNodeId));
    if (own) setFolded((current) => current.has(own.id) ? new Set([...current].filter((id) => id !== own.id)) : current);
  }, [selectedNodeId, setFolded]);

  const onNodeDragStart = useCallback((_: unknown, node: Node, moved: Node[]) => {
    beginHistory();
    setDragging(new Set((moved.length ? moved : [node]).map((item) => item.id)));
  }, [beginHistory]);
  const onNodeDragStop = useCallback((_: unknown, node: Node, moved: Node[]) => {
    const dropped = new Set((moved.length ? moved : [node]).map((item) => item.id));
    const state = useStudio.getState();
    for (const { nodeId, chapterId } of dropTargets(state.nodes, state.chapters, dropped, folded)) assignChapter([nodeId], chapterId);
    setDragging(EMPTY);
  }, [assignChapter, folded]);
  const selectedIds = nodes.filter((node) => node.selected).map((node) => node.id);

  // Deletions arrive through onDelete as one batch, so a node and its connections
  // share a single undo step. Change handlers apply everything else.
  const onNodesChange = useCallback((changes: NodeChange[]) => {
    // A closed chapter moves with everything in it.
    for (const change of changes) {
      if (change.type !== 'position' || !change.position || !isChapterNode(change.id)) continue;
      const frame = viewNodes.current.find((node) => node.id === change.id);
      if (!frame || frame.type !== 'chapter') continue;
      const [dx, dy] = [change.position.x - frame.position.x, change.position.y - frame.position.y];
      const own = new Set((frame as ChapterNode).data.chapter.nodeIds);
      if (dx || dy) setNodes(useStudio.getState().nodes.map((node) => own.has(node.id) ? { ...node, position: { x: node.position.x + dx, y: node.position.y + dy } } : node));
    }
    const remainingChanges = changes
      .filter((change) => change.type !== 'remove' && change.type !== 'add' && change.type !== 'replace' && !isChapterNode(change.id))
      .map((change) => {
        // Blocks under a folded chapter are drawn higher than they are saved.
        const up = change.type === 'position' ? lift.current.get(change.id) ?? 0 : 0;
        return change.type === 'position' && change.position && up ? { ...change, position: { x: change.position.x, y: change.position.y + up } } : change;
      }) as NodeChange<StudioNode>[];
    if (remainingChanges.length) setNodes(applyNodeChanges(remainingChanges, useStudio.getState().nodes));
  }, [setNodes]);

  const onEdgesChange = useCallback((changes: EdgeChange[]) => {
    const remainingChanges = changes.filter((change) => change.type !== 'remove');
    if (remainingChanges.length) setEdges(applyEdgeChanges(remainingChanges, useStudio.getState().edges));
  }, [setEdges]);

  const onDelete = useCallback(({ nodes: removedNodes, edges: removedEdges }: { nodes: Node[]; edges: StudioEdge[] }) => {
    onRemove(removedNodes.map((node) => node.id), removedEdges.map((edge) => edge.id));
  }, [onRemove]);

  const isValidConnection = useCallback((connection: Connection | StudioEdge) => canConnect(nodes, edges, innerConnection(connection)), [edges, nodes]);
  // The canvas can still report the selection of a moment ago; the store has the present one.
  const onSelectionChange = useCallback(() => onSelect(useStudio.getState().nodes.find((node) => node.selected)?.id ?? null), [onSelect]);
  const onConnect = useCallback((connection: Connection) => connect(innerConnection(connection)), [connect]);

  // A wire released over empty canvas offers the blocks that could take its other end.
  const onConnectEnd = useCallback((event: MouseEvent | TouchEvent, state: FinalConnectionState) => {
    // A wire that ended on a port, valid or not, is a connection attempt, not a request for a new block.
    if (state.isValid || !state.fromHandle || state.toHandle || state.toNode) return;
    const canvas = canvasRef.current;
    const target = event.target as Element | null;
    const point = 'changedTouches' in event ? event.changedTouches[0] : event;
    if (!canvas || !point || !target || !canvas.contains(target) || target.closest('.react-flow__panel, .connect-menu')) return;
    const bounds = canvas.getBoundingClientRect();
    const blocks = Array.from(canvas.querySelectorAll('.react-flow__node'), (element) => element.getBoundingClientRect());
    if (isNearAnyBlock({ x: point.clientX, y: point.clientY }, blocks)) return;
    const inner = innerHandle(state.fromHandle.id);
    const fromId = inner?.nodeId ?? state.fromHandle.nodeId;
    const pending = pendingLinkFor(useStudio.getState().nodes.find((node) => node.id === fromId), inner?.handle ?? state.fromHandle.id, state.fromHandle.type);
    if (!pending) return;
    // New blocks are about 200 px wide: one added for an input sits to the left of the drop point.
    const position = screenToFlowPosition({ x: point.clientX - (pending.handleType === 'target' ? 200 : 0), y: point.clientY - 40 });
    setConnectMenu({ pending, position, left: Math.min(point.clientX - bounds.left, bounds.width - 236), top: Math.min(point.clientY - bounds.top, bounds.height - 250) });
  }, [canvasRef, screenToFlowPosition]);

  const pickSuggestion = useCallback((suggestion: BlockSuggestion) => {
    if (!connectMenu) return;
    const { pending, position } = connectMenu;
    addConnectedNode(suggestion.component, position, { nodeId: pending.nodeId, handleId: pending.handleId, handleType: pending.handleType, portId: suggestion.port.id });
    setConnectMenu(null);
  }, [addConnectedNode, connectMenu]);
  const closeConnectMenu = useCallback(() => setConnectMenu(null), []);

  const onDrop = useCallback((event: DragEvent<HTMLDivElement>) => {
    event.preventDefault();
    const id = event.dataTransfer.getData('application/manim-component');
    const component = components.find((item) => item.id === id);
    if (!component) return;
    addNode(component, screenToFlowPosition({ x: event.clientX, y: event.clientY }));
  }, [addNode, components, screenToFlowPosition]);

  return <div className={`flow-canvas${onlyActive ? ' only-active' : ''}`} ref={canvasRef} onDrop={onDrop} onDragOver={(event) => { event.preventDefault(); event.dataTransfer.dropEffect = 'copy'; }}>
    <ChapterFold.Provider value={flipChapter}>
    <ChapterRender.Provider value={onRenderPart}>
    <ReactFlow nodes={view.nodes as Node[]} edges={viewEdges} nodeTypes={nodeTypes} edgeTypes={edgeTypes} onNodesChange={onNodesChange} onEdgesChange={onEdgesChange} onDelete={onDelete}
      onConnect={onConnect} onConnectEnd={onConnectEnd} isValidConnection={isValidConnection}
      onNodeDragStart={onNodeDragStart} onNodeDragStop={onNodeDragStop} onSelectionDragStart={(event, moved) => onNodeDragStart(event, moved[0], moved)} onSelectionDragStop={(event, moved) => onNodeDragStop(event, moved[0], moved)}
      onNodeClick={(_, node) => { if (!isChapterNode(node.id)) onSelect(node.id); else if ((node as ChapterNode).data.chapter.macro) selectMacro((node as ChapterNode).data.chapter.id); }}
      onNodeContextMenu={(event, node) => { if (!actions || isChapterNode(node.id)) return; event.preventDefault(); onSelect(node.id); actions.openMenu(node.id, { x: event.clientX, y: event.clientY }); }}
      onPaneClick={() => { onSelect(null); selectMacro(null); }} onSelectionChange={onSelectionChange}
      onMoveStart={(event) => { if (event) framed.current = false; }}
      attributionPosition="bottom-left" fitView fitViewOptions={fitOptions} minZoom={0.2} maxZoom={2} deleteKeyCode={['Backspace', 'Delete']} panActivationKeyCode={null} autoPanOnConnect={false} proOptions={{ hideAttribution: false }}>
      {minimap && <MiniMap pannable zoomable position="bottom-left" style={minimap} nodeColor={(node) => isChapterNode(node.id) ? 'transparent' : accentColor((node as StudioNode).data.category)} maskColor="var(--scrim)" />}
      <GraphTools fitOptions={fitOptions} minimapWidth={minimap?.width ?? 0} blockCount={nodes.length} onTidy={onTidy} chapterCount={chapters.length} allFolded={allFolded} selectedCount={selectedIds.length} onFit={fit}
        onFoldAll={() => setFolded(() => allFolded ? EMPTY : new Set(chapters.map((chapter) => chapter.id)))} onNewChapter={() => { addChapter(selectedIds); }} onMakeBlock={() => actions?.makeMacro(selectedIds)} />
      {timeline.length > 0 && <ActiveBlocks on={onlyActive} chapters={chapters} folded={folded} onFlip={setOnlyActive} onShow={showActive} />}
      {nodes.length === 0 && <div className="canvas-empty"><div className="canvas-empty-mark"><Plus size={18} /></div><strong>Start with a block</strong><span>Open Blocks on the left and click one, or drag it here. Shift+A finds one by name.</span></div>}
    </ReactFlow>
    </ChapterRender.Provider>
    </ChapterFold.Provider>
    {connectMenu && <ConnectMenu components={components} pending={connectMenu.pending} left={connectMenu.left} top={connectMenu.top}
      onPick={pickSuggestion} onClose={closeConnectMenu} />}
  </div>;
});
