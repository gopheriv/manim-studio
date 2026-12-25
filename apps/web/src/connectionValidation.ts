import type { PortDefinition, StudioEdge, StudioNode, StudioNodeData } from './types';

export function isTimelineAnimation(block: Pick<StudioNodeData, 'executionBehavior' | 'category' | 'kind'>): boolean {
  return block.executionBehavior !== undefined
    ? block.executionBehavior === 'animation'
    : block.category === 'Animation' || block.kind === 'wait';
}

export function isAnimationGroupInput(port: PortDefinition): boolean {
  return port.requiresCapabilities?.includes('groupable_animation') ?? false;
}

export function animationGroupOwners(nodes: StudioNode[], edges: StudioEdge[]): Map<string, string> {
  const handles = new Map<string, string>();
  for (const node of nodes) {
    const port = node.data.inputs.find(isAnimationGroupInput);
    if (port) handles.set(node.id, port.id);
  }
  return new Map(edges.filter((edge) => handles.get(edge.target) === (edge.targetHandle ?? 'object'))
    .map((edge) => [edge.source, edge.target]));
}

export function isPortConnectionCompatible(output: PortDefinition, input: PortDefinition): boolean {
  if (output.type !== input.type) return false;
  const available = new Set(output.capabilities ?? []);
  return (input.requiresCapabilities ?? []).every((capability) => available.has(capability));
}

export type Link = { source: string | null; target: string | null; sourceHandle?: string | null; targetHandle?: string | null };

/** Whether a wire may join two blocks: matching ports, a free input, and no animation group inside itself. */
export function canConnect(nodes: StudioNode[], edges: StudioEdge[], link: Link): boolean {
  const source = nodes.find((node) => node.id === link.source);
  const target = nodes.find((node) => node.id === link.target);
  if (!source || !target || source.id === target.id) return false;
  const output = source.data.outputs.find((port) => port.id === (link.sourceHandle ?? 'object'));
  const input = target.data.inputs.find((port) => port.id === (link.targetHandle ?? 'object'));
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
}

/** Outputs of other blocks that could feed an input, without making the graph run in a circle. */
export function connectable(nodes: StudioNode[], edges: StudioEdge[], targetId: string, targetHandle: string): Array<{ node: StudioNode; sourceHandle: string }> {
  const later = new Set([targetId]);
  for (const id of later) for (const edge of edges) if (edge.source === id) later.add(edge.target);
  return nodes.flatMap((node) => {
    if (later.has(node.id) || edges.some((edge) => edge.source === node.id && edge.target === targetId && edge.targetHandle === targetHandle)) return [];
    const output = node.data.outputs.find((port) => canConnect(nodes, edges, { source: node.id, target: targetId, sourceHandle: port.id, targetHandle }));
    return output ? [{ node, sourceHandle: output.id }] : [];
  });
}
