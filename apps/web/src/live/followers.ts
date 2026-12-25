import type { StudioEdge, StudioNode } from '../types';
import { parseCurve, type Evaluate } from './expression';
import { colorOf, inputOf, numberOf, SECANT, type LiveScene } from './scene';

const POINT = 'reactive.point_on_graph';

/** A point or secant that rides on a curve, with everything needed to place its handle exactly. */
export type Follower = {
  id: string; kind: 'point' | 'secant'; name: string; trackerId: string; symbol: string; lo: number; hi: number;
  axesId: string; delta: number; color: string | null; curve: (x: number) => number;
};

export function readFollowers(nodes: readonly StudioNode[], edges: readonly StudioEdge[], scene: LiveScene): Follower[] {
  return nodes.flatMap((node): Follower[] => {
    const kind = node.data.componentId === POINT ? 'point' : node.data.componentId === SECANT ? 'secant' : null;
    if (!kind) return [];
    const tracker = scene.trackers.find((item) => item.id === inputOf(edges, node.id, 'tracker'));
    const axesId = inputOf(edges, node.id, 'axes');
    const read: Evaluate | null = parseCurve(node.data.parameters.expression);
    if (!tracker || !axesId || !read) return [];
    return [{
      id: node.id, kind, name: node.data.name, trackerId: tracker.id, symbol: tracker.symbol, lo: tracker.lo, hi: tracker.hi,
      axesId, delta: numberOf(node, 'delta', 0), color: colorOf(node), curve: (x) => read({ x }),
    }];
  });
}
