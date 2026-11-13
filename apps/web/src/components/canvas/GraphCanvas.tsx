import { useCallback, type DragEvent } from 'react';
import { applyEdgeChanges, applyNodeChanges, Background, BackgroundVariant, Controls, MiniMap, ReactFlow, useReactFlow, type Connection, type EdgeChange, type NodeChange } from '@xyflow/react';
import { Plus } from 'lucide-react';
import StudioNodeView from './StudioNodeView';
import { useStudio } from '../../store';
import type { ComponentDefinition, StudioEdge, StudioNode } from '../../types';
import { animationGroupOwners, isAnimationGroupInput, isPortConnectionCompatible } from '../../connectionValidation';

export const nodeTypes = { studio: StudioNodeView };

export function GraphCanvas({ components, onSelect, onRemove, canvasRef }: { components: ComponentDefinition[]; onSelect: (id: string | null) => void; onRemove: (ids: string[], edgeIds: string[]) => void; canvasRef: { current: HTMLDivElement | null } }) {
  const nodes = useStudio((state) => state.nodes);
  const edges = useStudio((state) => state.edges);
  const setNodes = useStudio((state) => state.setNodes);
  const setEdges = useStudio((state) => state.setEdges);
  const connect = useStudio((state) => state.connect);
  const addNode = useStudio((state) => state.addNode);
  const beginHistory = useStudio((state) => state.beginHistory);
  const { screenToFlowPosition } = useReactFlow();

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

  const onDrop = useCallback((event: DragEvent<HTMLDivElement>) => {
    event.preventDefault();
    const id = event.dataTransfer.getData('application/manim-component');
    const component = components.find((item) => item.id === id);
    if (!component) return;
    addNode(component, screenToFlowPosition({ x: event.clientX, y: event.clientY }));
  }, [addNode, components, screenToFlowPosition]);

  return <div className="flow-canvas" ref={canvasRef} onDrop={onDrop} onDragOver={(event) => { event.preventDefault(); event.dataTransfer.dropEffect = 'copy'; }}>
    <ReactFlow nodes={nodes} edges={edges} nodeTypes={nodeTypes} onNodesChange={onNodesChange} onEdgesChange={onEdgesChange} onDelete={onDelete}
      onConnect={connect} isValidConnection={isValidConnection} onNodeDragStart={beginHistory} onNodeClick={(_, node) => onSelect(node.id)}
      onPaneClick={() => onSelect(null)} onSelectionChange={({ nodes: selected }) => onSelect(selected[0]?.id ?? null)}
      fitView fitViewOptions={{ padding: 0.24 }} minZoom={0.2} maxZoom={1.7} deleteKeyCode={['Backspace', 'Delete']}
      defaultEdgeOptions={{ type: 'smoothstep', animated: true }} connectionLineStyle={{ stroke: '#63d6c7', strokeWidth: 2 }}>
      <Background variant={BackgroundVariant.Dots} color="#293441" gap={19} size={1.2} />
      <MiniMap pannable zoomable nodeColor={(node) => {
        const studioNode = node as StudioNode;
        return studioNode.data.category === 'Animation' ? '#d19b64' : studioNode.data.category === 'Physics' ? '#aa8fe8' : studioNode.data.category === 'Control' ? '#e58bac' : '#55c4b6';
      }} maskColor="rgba(9, 13, 20, 0.78)" />
      <Controls position="bottom-left" showInteractive={false} />
      {nodes.length === 0 && <div className="canvas-empty"><div className="canvas-empty-mark"><Plus size={18} /></div><strong>Start with a component</strong><span>Drag one from the library or click a block to add it.</span></div>}
    </ReactFlow>
  </div>;
}
