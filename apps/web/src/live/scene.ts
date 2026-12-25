import type { ProjectGraph, StudioEdge, StudioNode, TimelineEvent } from '../types';
import { animationGroupOwners } from '../connectionValidation';
import { parseCurve, type Evaluate } from './expression';

export const TRACKER = 'reactive.scalar_tracker';
export const ANIMATE = 'animation.animate_tracker';
export const SECANT = 'reactive.secant_line';
export const FUNCTION_GRAPH = 'geometry.function_graph';
const SYMBOLS = ['t', 'u', 'v', 'w', 's'];

/** Trackers held at a value by hand while the video stays where it is. */
export type HeldValues = Readonly<Record<string, number>>;
export const NOTHING_HELD: HeldValues = Object.freeze({});

export type LiveTracker = { id: string; symbol: string; name: string; lo: number; hi: number };
export type LiveSecant = { id: string; trackerId: string | null; axesId: string | null; delta: number; color: string | null };
export type LiveScene = {
  trackers: LiveTracker[];
  secant: LiveSecant | null;
  /** The curve that f( ) reads. */
  curve: { id: string; color: string | null; evaluate: Evaluate } | null;
};

const SMOOTH_ERROR = 1 / (1 + Math.exp(5));

/** The same easing curves the renderer uses (scene_evaluator._progress). */
export function ease(easing: TimelineEvent['easing'], progress: number): number {
  const u = Math.min(1, Math.max(0, progress));
  switch (easing) {
    case 'smooth':
      return Math.min(1, Math.max(0, (1 / (1 + Math.exp(-10 * (u - 0.5))) - SMOOTH_ERROR) / (1 - 2 * SMOOTH_ERROR)));
    case 'ease_in_sine': return 1 - Math.cos((u * Math.PI) / 2);
    case 'ease_out_sine': return Math.sin((u * Math.PI) / 2);
    case 'ease_in_out_sine': return (1 - Math.cos(u * Math.PI)) / 2;
    default: return u;
  }
}

export const numberOf = (node: StudioNode | undefined, name: string, fallback: number) => {
  const value = Number(node?.data.parameters[name]);
  return Number.isFinite(value) ? value : fallback;
};
export const colorOf = (node: StudioNode | undefined) => {
  const value = node?.data.parameters.color;
  return typeof value === 'string' && /^#[0-9a-f]{6}$/i.test(value) ? value : null;
};
export const inputOf = (edges: readonly StudioEdge[], target: string, handle: string) =>
  edges.find((edge) => edge.target === target && edge.targetHandle === handle)?.source ?? null;

/** What can be measured in this scene. Trackers timed inside an animation group are left out: only a render knows them. */
export function readLiveScene(nodes: readonly StudioNode[], edges: readonly StudioEdge[]): LiveScene {
  const byId = new Map(nodes.map((node) => [node.id, node]));
  const owners = animationGroupOwners(nodes as StudioNode[], edges as StudioEdge[]);
  const grouped = new Set(nodes
    .filter((node) => node.data.componentId === ANIMATE && owners.has(node.id))
    .map((node) => inputOf(edges, node.id, 'tracker')));
  const trackers = nodes
    .filter((node) => node.data.componentId === TRACKER && !grouped.has(node.id))
    .slice(0, SYMBOLS.length)
    .map((node, index): LiveTracker => {
      const users = edges.filter((edge) => edge.source === node.id);
      const axes = users.map((edge) => byId.get(inputOf(edges, edge.target, 'axes') ?? '')).find(Boolean);
      const stops = [numberOf(node, 'value', 0), ...users
        .map((edge) => byId.get(edge.target))
        .filter((user) => user?.data.componentId === ANIMATE)
        .map((user) => numberOf(user, 'target_value', 0))];
      const low = Math.min(...stops);
      const high = Math.max(...stops);
      const room = high - low > 0 ? 0 : 1;
      return {
        id: node.id, symbol: SYMBOLS[index], name: node.data.name,
        lo: axes ? Math.min(low, numberOf(axes, 'x_min', low)) : low - room,
        hi: axes ? Math.max(high, numberOf(axes, 'x_max', high)) : high + room,
      };
    });

  const secantNode = nodes.find((node) => node.data.componentId === SECANT);
  const curveNode = nodes.find((node) => node.data.componentId === FUNCTION_GRAPH) ?? secantNode;
  const evaluate = curveNode ? parseCurve(curveNode.data.parameters.expression) : null;
  return {
    trackers,
    secant: secantNode ? {
      id: secantNode.id, trackerId: inputOf(edges, secantNode.id, 'tracker'), axesId: inputOf(edges, secantNode.id, 'axes'),
      delta: numberOf(secantNode, 'delta', 0), color: colorOf(secantNode),
    } : null,
    curve: curveNode && evaluate ? { id: curveNode.id, color: colorOf(curveNode), evaluate } : null,
  };
}

/** A tracker's value in the video, as a function of time. Read the scene once, then ask for as many times as needed. */
export function trackerMotion(id: string, nodes: readonly StudioNode[], edges: readonly StudioEdge[], timeline: readonly TimelineEvent[]): (time: number) => number {
  const byId = new Map(nodes.map((node) => [node.id, node]));
  const from = numberOf(byId.get(id), 'value', 0);
  const sweeps = timeline
    .filter((event) => byId.get(event.nodeId)?.data.componentId === ANIMATE && inputOf(edges, event.nodeId, 'tracker') === id)
    .sort((left, right) => left.start - right.start)
    .map((event) => ({ event, target: numberOf(byId.get(event.nodeId), 'target_value', NaN) }));
  return (time) => {
    let value = from;
    for (const { event, target } of sweeps) {
      if (event.start > time) break;
      const to = Number.isFinite(target) ? target : value;
      value += (to - value) * ease(event.easing, event.duration > 0 ? (time - event.start) / event.duration : 1);
    }
    return value;
  };
}

/** A tracker's value in the video at one time. */
export function trackerValueAt(id: string, time: number, nodes: readonly StudioNode[], edges: readonly StudioEdge[], timeline: readonly TimelineEvent[]): number {
  return trackerMotion(id, nodes, edges, timeline)(time);
}

/** The scene as it looks with some trackers held: the graph sent for evaluation, never the one that is saved. */
export function holdGraph(graph: ProjectGraph, held: HeldValues): ProjectGraph {
  if (!Object.keys(held).length) return graph;
  const heldBy = new Map(graph.edges.filter((edge) => edge.targetHandle === 'tracker' && edge.source in held).map((edge) => [edge.target, held[edge.source]]));
  return {
    ...graph,
    nodes: graph.nodes.map((node) => {
      if (node.componentId === TRACKER && node.id in held) return { ...node, parameters: { ...node.parameters, value: held[node.id] } };
      const value = node.componentId === ANIMATE ? heldBy.get(node.id) : undefined;
      return value === undefined ? node : { ...node, parameters: { ...node.parameters, target_value: value } };
    }),
  };
}

export type Trace = { path: string; low: number; high: number };

/** A small graph of a value over the whole video, in a 100 by 24 box. */
export function trace(valueAt: (time: number) => number, duration: number, steps = 80): Trace {
  const values = Array.from({ length: steps + 1 }, (_, index) => valueAt((duration * index) / steps));
  const finite = values.filter(Number.isFinite);
  if (!finite.length) return { path: '', low: 0, high: 0 };
  const low = Math.min(...finite);
  const high = Math.max(...finite);
  let pen = false;
  let path = '';
  values.forEach((value, index) => {
    if (!Number.isFinite(value)) { pen = false; return; }
    path += `${pen ? 'L' : 'M'}${((100 * index) / steps).toFixed(1)} ${tracePosition({ low, high }, value).toFixed(1)}`;
    pen = true;
  });
  return { path, low, high };
}

/** Where a value sits in the trace box, from 2 (highest) to 22 (lowest). */
export function tracePosition(range: { low: number; high: number }, value: number): number {
  if (range.high - range.low < 1e-6 || !Number.isFinite(value)) return 12;
  return Math.min(22, Math.max(2, 22 - (20 * (value - range.low)) / (range.high - range.low)));
}
