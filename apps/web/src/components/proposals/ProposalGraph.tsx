import { useEffect, useId, useMemo, useRef, useState } from 'react';
import { Background, BackgroundVariant, Controls, ReactFlow, ReactFlowProvider, useReactFlow } from '@xyflow/react';
import StudioNodeView from '../canvas/StudioNodeView';
import type { ComponentDefinition, GraphProposalReview, ProjectGraph, StudioEdge, StudioNode, TimelineEvent } from '../../types';

type Change = 'added' | 'modified' | 'removed';
const labels: Record<Change, string> = { added: 'Added', modified: 'Modified', removed: 'Removed' };
const nodeTypes = { studio: StudioNodeView };
const edgeOptions = { type: 'smoothstep' };

function graphChanges(proposal: GraphProposalReview, baseGraph?: ProjectGraph, baseTimeline?: TimelineEvent[]) {
  const nodes = new Map<string, Change>();
  const edges = new Map<string, Change>();
  const previousEdges = new Map(baseGraph?.edges.map((edge) => [edge.id, edge]));
  const previousEvents = new Map(baseTimeline?.map((event) => [event.id, event]));
  const markModified = (id: string) => {
    if (!nodes.has(id)) nodes.set(id, 'modified');
  };
  for (const operation of proposal.patch.operations) {
    switch (operation.op) {
      case 'add_node':
        nodes.set(operation.node.id, 'added');
        break;
      case 'remove_node':
        nodes.set(operation.node_id, 'removed');
        break;
      case 'replace_node':
        markModified(operation.node.id);
        break;
      case 'update_parameters':
        markModified(operation.node_id);
        break;
      case 'connect':
        edges.set(operation.edge.id, edges.has(operation.edge.id) ? 'modified' : 'added');
        markModified(operation.edge.source);
        markModified(operation.edge.target);
        break;
      case 'disconnect': {
        edges.set(operation.edge_id, 'removed');
        const edge = previousEdges.get(operation.edge_id);
        if (edge) {
          markModified(edge.source);
          markModified(edge.target);
        }
        break;
      }
      case 'add_event':
      case 'update_timing':
        markModified(operation.event.nodeId);
        break;
      case 'remove_event': {
        const event = previousEvents.get(operation.event_id);
        if (event) markModified(event.nodeId);
        break;
      }
    }
  }
  return { nodes, edges };
}

function ProposalFlow({ graph, definitions, changes, original }: {
  graph: ProjectGraph;
  definitions: ComponentDefinition[];
  changes: ReturnType<typeof graphChanges>;
  original: boolean;
}) {
  const { fitView } = useReactFlow<StudioNode, StudioEdge>();
  const { nodes, edges, highlighted } = useMemo(() => {
    const catalog = new Map(definitions.map((component) => [component.id, component]));
    const nodes: StudioNode[] = graph.nodes.map((node) => {
      const component = catalog.get(node.componentId);
      const change = changes.nodes.get(node.id);
      const name = component?.name ?? node.componentId;
      return {
        id: node.id,
        type: 'studio',
        position: node.position,
        className: change ? `proposal-node-${change}` : undefined,
        ariaLabel: `${name}, ${node.id}${change ? `, ${labels[change]}` : ''}`,
        data: {
          componentId: node.componentId, name, category: component?.category ?? 'Component',
          description: component?.description ?? '', kind: component?.kind ?? '',
          parameters: node.parameters, inputs: component?.inputs ?? [], outputs: component?.outputs ?? [],
          proposalChange: change,
        },
      };
    });
    const edges: StudioEdge[] = graph.edges.map((edge) => {
      const change = changes.edges.get(edge.id);
      const showChange = change && (original ? change !== 'added' : change !== 'removed');
      return { ...edge, className: showChange ? `proposal-edge-${change}` : undefined };
    });
    return { nodes, edges, highlighted: nodes.filter((node) => changes.nodes.has(node.id)).map(({ id }) => ({ id })) };
  }, [graph, definitions, changes, original]);

  return <>
    <div className="proposal-graph-tools">
      {highlighted.length > 0 && <button type="button" className="button button-outline compact"
        onClick={() => void fitView({ nodes: highlighted, padding: 0.25, maxZoom: 1.45, duration: 180 })}>Focus changed blocks</button>}
      <button type="button" className="button button-outline compact"
        onClick={() => void fitView({ padding: 0.2, maxZoom: 1.45, duration: 180 })}>Fit graph</button>
    </div>
    <div className="proposal-graph-canvas" role="region" aria-label={original ? 'Original scene graph' : 'Candidate scene graph'}>
      {nodes.length > 0 ? <ReactFlow<StudioNode, StudioEdge> nodes={nodes} edges={edges} nodeTypes={nodeTypes}
        fitView fitViewOptions={{ padding: 0.2, maxZoom: 1.45 }} minZoom={0.05} maxZoom={2}
        nodesDraggable={false} nodesConnectable={false} elementsSelectable={false} edgesFocusable={false}
        deleteKeyCode={null} disableKeyboardA11y defaultEdgeOptions={edgeOptions}
        ariaLabelConfig={{ 'node.a11yDescription.default': 'Read-only scene block.' }}>
        <Background variant={BackgroundVariant.Dots} color="#344252" gap={20} size={1} />
        <Controls showInteractive={false} showFitView={false} />
      </ReactFlow> : <p className="proposal-graph-empty">This scene has no blocks.</p>}
    </div>
  </>;
}

export default function ProposalGraph({ proposal, baseGraph, baseTimeline, components, stale }: {
  proposal: GraphProposalReview;
  baseGraph: ProjectGraph;
  baseTimeline: TimelineEvent[];
  components: ComponentDefinition[];
  stale: boolean;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const titleId = useId();
  const [open, setOpen] = useState(false);
  const [original, setOriginal] = useState(false);
  const showOriginal = original && !stale;
  const changes = useMemo(
    () => graphChanges(proposal, stale ? undefined : baseGraph, stale ? undefined : baseTimeline),
    [proposal, baseGraph, baseTimeline, stale],
  );
  useEffect(() => {
    if (open && !dialog.current?.open) dialog.current?.showModal();
  }, [open]);

  return <>
    <button type="button" className="button button-outline" onClick={() => setOpen(true)}>View proposed graph</button>
    <dialog ref={dialog} className="proposal-graph-dialog" aria-labelledby={titleId} onClose={() => { setOpen(false); setOriginal(false); }}>
      {open && <>
        <header className="proposal-graph-heading">
          <h2 id={titleId}>Proposed graph</h2>
          <button type="button" className="button button-outline compact" onClick={() => dialog.current?.close()}>Close</button>
        </header>
        {!stale && <div className="proposal-graph-switch" role="group" aria-label="Graph version">
          <button type="button" className="button button-outline compact" aria-pressed={!showOriginal} onClick={() => setOriginal(false)}>Candidate</button>
          <button type="button" className="button button-outline compact" aria-pressed={showOriginal} onClick={() => setOriginal(true)}>Original</button>
        </div>}
        <ReactFlowProvider key={showOriginal ? 'original' : 'candidate'}>
          <ProposalFlow graph={showOriginal ? baseGraph : proposal.graph} definitions={components} changes={changes} original={showOriginal} />
        </ReactFlowProvider>
      </>}
    </dialog>
  </>;
}
