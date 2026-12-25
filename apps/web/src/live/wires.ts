import { isTimelineAnimation } from '../connectionValidation';
import type { StudioEdge, StudioNode, TimelineEvent } from '../types';
import { ANIMATE, colorOf, type HeldValues } from './scene';

/** The colour of things that have none of their own, such as a tracker. */
export const INK = 'var(--ivory)';

/** Each block's own colour, or the colour of the object it works on. */
export function blockTints(nodes: readonly StudioNode[], edges: readonly StudioEdge[]): Map<string, string> {
  const byId = new Map(nodes.map((node) => [node.id, node]));
  const firstSource = new Map<string, string>();
  for (const edge of edges) if (!firstSource.has(edge.target)) firstSource.set(edge.target, edge.source);
  return new Map(nodes.map((node) => {
    const own = colorOf(node);
    const source = isTimelineAnimation(node.data) ? byId.get(firstSource.get(node.id) ?? '') : undefined;
    return [node.id, own ?? colorOf(source) ?? INK];
  }));
}

/** While an animation runs, which wires carry something, and which way it travels. */
export type WireSpan = { start: number; end: number; direction: 1 | -1 };

export function wireSpans(nodes: readonly StudioNode[], edges: readonly StudioEdge[], timeline: readonly TimelineEvent[]): Map<string, WireSpan[]> {
  const byId = new Map(nodes.map((node) => [node.id, node]));
  const isAnimation = (id: string) => { const node = byId.get(id); return Boolean(node && isTimelineAnimation(node.data)); };
  const spans = new Map<string, WireSpan[]>();
  for (const event of timeline) {
    const sweep = byId.get(event.nodeId)?.data.componentId === ANIMATE;
    const add = (edge: StudioEdge, direction: 1 | -1) =>
      spans.set(edge.id, [...(spans.get(edge.id) ?? []), { start: event.start, end: event.start + event.duration, direction }]);
    for (const incoming of edges) {
      if (incoming.target !== event.nodeId) continue;
      // Sweeping a tracker drives the tracker, and through it every object that follows it.
      add(incoming, sweep ? -1 : 1);
      for (const edge of edges) {
        if (sweep ? edge.source === incoming.source && !isAnimation(edge.target) : edge.target === incoming.source) add(edge, 1);
      }
    }
  }
  return spans;
}

export function wireFlow(spans: readonly WireSpan[] | undefined, time: number): 1 | -1 | 0 {
  return spans?.find((span) => time >= span.start && time < span.end)?.direction ?? 0;
}

/** The wires that carry a value held by hand. */
export function heldWires(nodes: readonly StudioNode[], edges: readonly StudioEdge[], held: HeldValues): Set<string> {
  const byId = new Map(nodes.map((node) => [node.id, node]));
  return new Set(edges.filter((edge) => {
    const target = byId.get(edge.target);
    return edge.source in held && target && !isTimelineAnimation(target.data);
  }).map((edge) => edge.id));
}
