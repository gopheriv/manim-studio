import { followEdges } from './bindings';
import { isTimelineAnimation } from './connectionValidation';
import type { StudioEdge, StudioNode } from './types';

const NONE: ReadonlySet<string> = new Set();

function reach(start: ReadonlySet<string>, next: ReadonlyMap<string, string[]>, allowed: (id: string) => boolean = () => true): Set<string> {
  const found = new Set(start);
  for (const id of found) for (const other of next.get(id) ?? []) if (allowed(other)) found.add(other);
  return found;
}

const group = (pairs: Array<[string, string]>) => {
  const groups = new Map<string, string[]>();
  for (const [key, value] of pairs) groups.set(key, [...(groups.get(key) ?? []), value]);
  return groups;
};

function compute(nodes: readonly StudioNode[], edges: readonly StudioEdge[]): ReadonlySet<string> {
  if (!nodes.some((node) => node.data.bypass)) return NONE;
  const byId = new Map(nodes.map((node) => [node.id, node]));
  const wires = edges.filter((edge) => byId.has(edge.source) && byId.has(edge.target));
  const follows = followEdges(nodes);
  const sources = group([...wires, ...follows].map((edge) => [edge.target, edge.source]));
  const targets = group([...wires, ...follows].map((edge) => [edge.source, edge.target]));
  const gone = new Set(nodes.filter((node) => node.data.bypass === 'mute').map((node) => node.id));
  const solo = new Set(nodes.filter((node) => node.data.bypass === 'solo').map((node) => node.id));
  if (solo.size) {
    const made = reach(solo, sources);
    const shown = reach(made, targets, (id) => isTimelineAnimation(byId.get(id)!.data));
    const kept = reach(shown, sources);
    for (const node of nodes) if (!kept.has(node.id) && node.data.category !== 'Scene') gone.add(node.id);
  }
  const feeds = group(wires.filter((edge) => byId.get(edge.target)!.data.inputs.some((port) => port.required && port.id === (edge.targetHandle ?? 'object')))
    .map((edge) => [`${edge.target}/${edge.targetHandle ?? 'object'}`, edge.source]));
  for (let changed = true; changed;) {
    changed = false;
    // A value that an expression follows is needed as much as a required input.
    for (const { source, target } of follows) if (gone.has(source) && !gone.has(target)) { gone.add(target); changed = true; }
    for (const [port, from] of feeds) {
      const target = port.slice(0, port.lastIndexOf('/'));
      if (!gone.has(target) && from.every((id) => gone.has(id))) { gone.add(target); changed = true; }
    }
  }
  return gone;
}

let last: { nodes: readonly StudioNode[]; edges: readonly StudioEdge[]; result: ReadonlySet<string> } | null = null;

/** Blocks that are not in the video for now: the muted ones and what needs them, or all but the solo ones. The API uses the same rules (bypass.py). */
export function bypassedNodes(nodes: readonly StudioNode[], edges: readonly StudioEdge[]): ReadonlySet<string> {
  if (last?.nodes !== nodes || last.edges !== edges) last = { nodes, edges, result: compute(nodes, edges) };
  return last.result;
}
