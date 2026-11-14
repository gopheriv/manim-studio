import type { ComponentDefinition, PortDefinition, StudioNode } from './types';
import { isPortConnectionCompatible } from './connectionValidation';

/** One end of a connection that is waiting for its other end: a dragged wire, or a block's unused output. */
export type PendingLink = { nodeId: string; handleId: string; handleType: 'source' | 'target'; port: PortDefinition };

export type BlockSuggestion = { component: ComponentDefinition; port: PortDefinition };

const INTRODUCERS = ['animation.create', 'animation.write', 'animation.fade_in'];

export function pendingLinkFor(node: StudioNode | undefined, handleId: string | null | undefined, handleType: 'source' | 'target'): PendingLink | null {
  const ports = handleType === 'source' ? node?.data.outputs : node?.data.inputs;
  const port = ports?.find((item) => item.id === (handleId ?? 'object'));
  return node && port ? { nodeId: node.id, handleId: port.id, handleType, port } : null;
}

/** Whether a wire dragged from `pending` may end on `port` of another block (types and capabilities; the canvas checks the rest). */
export function canLinkTo(pending: PendingLink, port: PortDefinition, portType: 'source' | 'target'): boolean {
  if (portType === pending.handleType) return false;
  return pending.handleType === 'source' ? isPortConnectionCompatible(pending.port, port) : isPortConnectionCompatible(port, pending.port);
}

export type ScreenRect = { left: number; top: number; right: number; bottom: number };

/**
 * Whether a point is on or just beside a block. Ports stick out of a block's edge, and the element under the
 * pointer is unreliable there, so a wire released within `margin` of a block is never treated as dropped on empty canvas.
 */
export function isNearAnyBlock(point: { x: number; y: number }, blocks: ScreenRect[], margin = 18): boolean {
  return blocks.some((rect) => point.x >= rect.left - margin && point.x <= rect.right + margin
    && point.y >= rect.top - margin && point.y <= rect.bottom + margin);
}

/** The first port of `component` that the pending end can connect to. */
export function compatiblePort(component: ComponentDefinition, pending: PendingLink): PortDefinition | undefined {
  return pending.handleType === 'source'
    ? component.inputs.find((port) => canLinkTo(pending, port, 'target'))
    : component.outputs.find((port) => canLinkTo(pending, port, 'source'));
}

function rank(component: ComponentDefinition, port: PortDefinition, pending: PendingLink): number {
  if (pending.handleType === 'target') {
    // Dragging from an input: blocks that need nothing else come first.
    return component.inputs.filter((item) => item.required).length;
  }
  const introducer = INTRODUCERS.indexOf(component.id);
  if (pending.port.type === 'mobject' && introducer >= 0) return introducer;
  // Then blocks whose compatible input is required (the wire is what they are waiting for), then the rest.
  return 10 + (component.executionBehavior === 'animation' ? 0 : 10) + (port.required ? 0 : 5);
}

/** Blocks that can take the other end of a pending connection, most likely first, filtered by a typed query. */
export function suggestBlocks(components: ComponentDefinition[], pending: PendingLink, query = '', limit = 8): BlockSuggestion[] {
  const words = query.toLowerCase().split(/\s+/).filter(Boolean);
  const matches: Array<BlockSuggestion & { order: number }> = [];
  for (const component of components) {
    const port = compatiblePort(component, pending);
    if (!port) continue;
    const haystack = `${component.name} ${component.id} ${component.category} ${component.tags.join(' ')}`.toLowerCase();
    if (!words.every((word) => haystack.includes(word))) continue;
    matches.push({ component, port, order: rank(component, port, pending) });
  }
  return matches.sort((a, b) => a.order - b.order || a.component.name.localeCompare(b.component.name)).slice(0, limit)
    .map(({ component, port }) => ({ component, port }));
}

/** Animations that can introduce a visual block, best fit first: text is written, shapes are created. */
export function showWithOptions(components: ComponentDefinition[], category: string): ComponentDefinition[] {
  const order = category === 'Text' ? ['animation.write', 'animation.fade_in', 'animation.create'] : INTRODUCERS;
  return order.map((id) => components.find((component) => component.id === id)).filter((component): component is ComponentDefinition => Boolean(component));
}
