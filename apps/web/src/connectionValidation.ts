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
