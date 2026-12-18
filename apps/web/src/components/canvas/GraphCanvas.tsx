import { memo, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, type DragEvent } from 'react';
import { applyEdgeChanges, applyNodeChanges, Background, BackgroundVariant, Controls, MiniMap, ReactFlow, useReactFlow, type Connection, type EdgeChange, type FinalConnectionState, type NodeChange } from '@xyflow/react';
import { Plus } from 'lucide-react';
import StudioNodeView from './StudioNodeView';
import { useStudio } from '../../store';
import type { ComponentDefinition, StudioEdge, StudioNode } from '../../types';
import { animationGroupOwners, isAnimationGroupInput, isPortConnectionCompatible } from '../../connectionValidation';
import { accentColor } from '../../blockVisuals';
import { fitViewOptions, minimapSize } from '../../canvasLayout';
import { isNearAnyBlock, pendingLinkFor, type BlockSuggestion, type PendingLink } from '../../connectionSuggestions';
import { ConnectMenu } from './ConnectMenu';

export const nodeTypes = { studio: StudioNodeView };

export const GraphCanvas = memo(function GraphCanvas({ components, onSelect, onRemove, canvasRef }: { components: ComponentDefinition[]; onSelect: (id: string | null) => void; onRemove: (ids: string[], edgeIds: string[]) => void; canvasRef: { current: HTMLDivElement | null } }) {
  const nodes = useStudio((state) => state.nodes);
  const edges = useStudio((state) => state.edges);
  const setNodes = useStudio((state) => state.setNodes);
  const setEdges = useStudio((state) => state.setEdges);
  const connect = useStudio((state) => state.connect);
  const addNode = useStudio((state) => state.addNode);
  const beginHistory = useStudio((state) => state.beginHistory);
  const addConnectedNode = useStudio((state) => state.addConnectedNode);
  const [connectMenu, setConnectMenu] = useState<{ pending: PendingLink; left: number; top: number; position: { x: number; y: number } } | null>(null);
  const { fitView, screenToFlowPosition } = useReactFlow();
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
  const minimap = canvasSize ? minimapSize(canvasSize.width, canvasSize.height) : minimapSize(Infinity, Infinity);
  const fitOptions = useMemo(() => fitViewOptions(minimap), [minimap]);
  const fitOptionsRef = useRef(fitOptions);
  useLayoutEffect(() => { fitOptionsRef.current = fitOptions; }, [fitOptions]);
  // Frame each newly loaded graph; otherwise it keeps the previous scene's pan and zoom and can sit off screen.
  const graphLoads = useStudio((state) => state.graphLoads);
  useEffect(() => {
    if (graphLoads <= 1) return;
    const frame = window.requestAnimationFrame(() => void fitView(fitOptionsRef.current));
    return () => window.cancelAnimationFrame(frame);
  }, [fitView, graphLoads]);

  // Deletions arrive through onDelete as one batch, so a node and its connections
  // share a single undo step. Change handlers apply everything else.
  const onNodesChange = useCallback((changes: NodeChange<StudioNode>[]) => {
    const remainingChanges = changes.filter((change) => change.type !== 'remove');
    if (remainingChanges.length) setNodes(applyNodeChanges(remainingChanges, useStudio.getState().nodes));
  }, [setNodes]);

  const onEdgesChange = useCallback((changes: EdgeChange[]) => {
    const remainingChanges = changes.filter((change) => change.type !== 'remove');
    if (remainingChanges.length) setEdges(applyEdgeChanges(remainingChanges, useStudio.getState().edges));
  }, [setEdges]);

  const onDelete = useCallback(({ nodes: removedNodes, edges: removedEdges }: { nodes: StudioNode[]; edges: StudioEdge[] }) => {
    onRemove(removedNodes.map((node) => node.id), removedEdges.map((edge) => edge.id));
  }, [onRemove]);

  const isValidConnection = useCallback((connection: Connection | StudioEdge) => {
    const source = nodes.find((node) => node.id === connection.source);
    const target = nodes.find((node) => node.id === connection.target);
    if (!source || !target || source.id === target.id) return false;
    const output = source.data.outputs.find((port) => port.id === (connection.sourceHandle ?? 'object'));
    const input = target.data.inputs.find((port) => port.id === (connection.targetHandle ?? 'object'));
    if (!output || !input || !isPortConnectionCompatible(output, input)) return false;
    if (!input.multiple && edges.some((edge) => edge.target === target.id && edge.targetHandle === input.id)) return false;
    if (isAnimationGroupInput(input)) {
      const owners = animationGroupOwners(nodes, edges);
      if (owners.has(source.id) || edges.filter((edge) => edge.target === target.id && edge.targetHandle === input.id).length >= 12) return false;
      let parent: string | undefined = target.id;
      const visited = new Set<string>();
      while (parent && !visited.has(parent)) {
        if (parent === source.id) return false;
        visited.add(parent);
        parent = owners.get(parent);
      }
    }
    return true;
  }, [edges, nodes]);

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
    const pending = pendingLinkFor(useStudio.getState().nodes.find((node) => node.id === state.fromHandle?.nodeId), state.fromHandle.id, state.fromHandle.type);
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

  return <div className="flow-canvas" ref={canvasRef} onDrop={onDrop} onDragOver={(event) => { event.preventDefault(); event.dataTransfer.dropEffect = 'copy'; }}>
    <ReactFlow nodes={nodes} edges={edges} nodeTypes={nodeTypes} onNodesChange={onNodesChange} onEdgesChange={onEdgesChange} onDelete={onDelete}
      onConnect={connect} onConnectEnd={onConnectEnd} isValidConnection={isValidConnection} onNodeDragStart={beginHistory} onNodeClick={(_, node) => onSelect(node.id)}
      onPaneClick={() => onSelect(null)} onSelectionChange={({ nodes: selected }) => onSelect(selected[0]?.id ?? null)}
      fitView fitViewOptions={fitOptions} minZoom={0.2} maxZoom={1.7} deleteKeyCode={['Backspace', 'Delete']}
      defaultEdgeOptions={{ type: 'smoothstep', animated: true }} connectionLineStyle={{ stroke: '#63d6c7', strokeWidth: 2 }}>
      <Background variant={BackgroundVariant.Dots} color="#293441" gap={19} size={1.2} />
      {minimap && <MiniMap pannable zoomable style={minimap} nodeColor={(node) => accentColor((node as StudioNode).data.category)} maskColor="rgba(9, 13, 20, 0.78)" />}
      {/* The Fit view button needs the same padding; without it React Flow uses an even 10 %. */}
      <Controls position="bottom-left" showInteractive={false} fitViewOptions={fitOptions} />
      {nodes.length === 0 && <div className="canvas-empty"><div className="canvas-empty-mark"><Plus size={18} /></div><strong>Start with a component</strong><span>Drag one from the library or click a block to add it.</span></div>}
    </ReactFlow>
    {connectMenu && <ConnectMenu components={components} pending={connectMenu.pending} left={connectMenu.left} top={connectMenu.top}
      onPick={pickSuggestion} onClose={closeConnectMenu} />}
  </div>;
});
