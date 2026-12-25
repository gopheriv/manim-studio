import type { BindingProperty, ParameterBinding, ParameterDefinition, StudioEdge, StudioNode } from './types';
import { parseExpression, unknownWord } from './live/expression';

export type Bindings = Record<string, ParameterBinding>;
export type BindingPatch = Record<string, ParameterBinding | null>;

/** The handle of a bound block that the drawn (not saved) links to its sources end on. */
export const FOLLOW_HANDLE = 'fx';
export const BLOCK_PROPERTIES = [
  ['x', 'Center x'], ['y', 'Center y'], ['left', 'Left edge'], ['right', 'Right edge'], ['top', 'Top edge'], ['bottom', 'Bottom edge'],
  ['width', 'Width'], ['height', 'Height'],
] as const satisfies ReadonlyArray<readonly [BindingProperty, string]>;
const NAMES = ['t', 'u', 'v', 'w', 'a', 'b', 'c', 'd'];

const has = (node: StudioNode, type: string) => node.data.outputs.some((port) => port.type === type);
export const isTrackerNode = (node: StudioNode) => has(node, 'tracker');
const isDrawn = (node: StudioNode) => has(node, 'mobject');

/** The parts of a parameter that can follow something: itself, or the coordinates of a point. */
export function bindableKeys(bindable: readonly string[] | undefined, name: string): string[] {
  return (bindable ?? []).filter((key) => key === name || key === `${name}[0]` || key === `${name}[1]`);
}

/** A copy's bindings: values from blocks that were copied too come from their copies. `keep` leaves the others as they are. */
export function remapBindings(bindings: Bindings | null | undefined, ids: ReadonlyMap<string, string>, keep: boolean): Bindings | undefined {
  const entries = Object.entries(bindings ?? {}).flatMap(([name, binding]) => {
    const sources = Object.entries(binding.sources).map(([key, source]) => [key, { ...source, nodeId: ids.get(source.nodeId) ?? (keep ? source.nodeId : '') }] as const);
    return sources.some(([, source]) => !source.nodeId) ? [] : [[name, { ...binding, sources: Object.fromEntries(sources) }] as const];
  });
  return entries.length ? Object.fromEntries(entries) : undefined;
}

export function withBindings(node: StudioNode, bindings: Bindings | undefined): StudioNode {
  const data = { ...node.data };
  delete data.bindings;
  return { ...node, data: bindings && Object.keys(bindings).length ? { ...data, bindings } : data };
}

/** null takes the binding of that parameter away. */
export function patchBindings(bindings: Bindings | undefined, patch: BindingPatch): Bindings | undefined {
  const entries = Object.entries({ ...bindings, ...patch }).filter((entry): entry is [string, ParameterBinding] => entry[1] !== null);
  return entries.length ? Object.fromEntries(entries) : undefined;
}

/** A parameter whose source is gone has its own value again. */
export function dropBindingsTo(nodes: StudioNode[], gone: ReadonlySet<string>): StudioNode[] {
  return nodes.map((node) => {
    const own = Object.entries(node.data.bindings ?? {});
    const left = own.filter(([, binding]) => !Object.values(binding.sources).some((source) => gone.has(source.nodeId)));
    return left.length === own.length ? node : withBindings(node, Object.fromEntries(left));
  });
}

/** The blocks whose values a block's parameters follow. */
export function bindingSources(node: Pick<StudioNode, 'data'>): string[] {
  return [...new Set(Object.values(node.data.bindings ?? {}).flatMap((binding) => Object.values(binding.sources).map((source) => source.nodeId)))];
}

/** Links to draw from each source to the block that follows it. They are not wires: the binding itself is what is saved. */
export function followEdges(nodes: readonly StudioNode[]): StudioEdge[] {
  if (!nodes.some((node) => node.data.bindings)) return [];
  const byId = new Map(nodes.map((node) => [node.id, node]));
  return nodes.flatMap((node) => bindingSources(node).flatMap((id): StudioEdge[] => {
    const output = byId.get(id)?.data.outputs[0];
    return output ? [{ id: `fx:${id}:${node.id}`, source: id, sourceHandle: output.id, target: node.id, targetHandle: FOLLOW_HANDLE,
      selectable: false, deletable: false, focusable: false, reconnectable: false, data: { follows: true } }] : [];
  }));
}

/** Blocks that a block's parameters may follow: those that do not depend on it themselves. Trackers come first. */
export function possibleSources(node: StudioNode, nodes: readonly StudioNode[], edges: readonly StudioEdge[]): StudioNode[] {
  const after = new Map<string, string[]>();
  for (const { source, target } of [...edges, ...followEdges(nodes)]) after.set(source, [...(after.get(source) ?? []), target]);
  const dependent = new Set([node.id]);
  for (const id of dependent) for (const next of after.get(id) ?? []) dependent.add(next);
  const free = nodes.filter((other) => !dependent.has(other.id));
  return [...free.filter(isTrackerNode), ...free.filter((other) => !isTrackerNode(other) && isDrawn(other))];
}

/** Blocks of one kind have the same name, so the later ones get a number. */
export function sourceNames(nodes: readonly StudioNode[]): Map<string, string> {
  const seen = new Map<string, number>();
  return new Map(nodes.map((node) => {
    const count = (seen.get(node.data.name) ?? 0) + 1;
    seen.set(node.data.name, count);
    return [node.id, count > 1 ? `${node.data.name} ${count}` : node.data.name];
  }));
}

/** Which property of a block a parameter most likely wants. */
export function likelyProperty(key: string): BindingProperty {
  if (/(^|_)y$|\[1\]$/.test(key)) return 'y';
  if (/(^|_)x$|\[0\]$/.test(key)) return 'x';
  return key.includes('height') ? 'height' : 'width';
}

export const nextName = (taken: readonly string[]) => NAMES.find((name) => !taken.includes(name)) ?? `v${taken.length + 1}`;

export function followBinding(source: StudioNode, key: string, spec: ParameterDefinition, current: unknown): ParameterBinding {
  const property = isTrackerNode(source) ? 'value' : likelyProperty(key);
  const name = property === 'value' ? 't' : 'a';
  const color = typeof current === 'string' ? current : '#ffffff';
  return { expression: name, sources: { [name]: { nodeId: source.id, property } }, ...(spec.type === 'color' ? { colors: [color, '#ffffff'] as [string, string] } : {}) };
}

/** Why an expression cannot be used, or null when it can. The API checks it again. */
export function expressionProblem(expression: string, names: readonly string[]): string | null {
  const unknown = unknownWord(expression, names);
  if (unknown) return `${unknown} is not one of the values below.`;
  return parseExpression(expression, names) ? null : 'Finish the expression, or add brackets, for example 1 + (1/2)*sin(t).';
}
