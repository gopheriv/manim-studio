import { chapterByNode } from './chapters';
import { isTimelineAnimation } from './connectionValidation';
import { parameterPresentation } from './parameterEditing';
import type { Chapter, ComponentDefinition, Macro, MacroPort, ProjectGraph, StudioEdge, StudioNode, TimelineEvent } from './types';

/** The parts a reusable block can show, each with whether it should at first. */
export type MacroChoice = {
  parameters: Array<Macro['parameters'][number] & { on: boolean }>;
  inputs: Array<MacroPort & { on: boolean }>;
  outputs: Array<MacroPort & { on: boolean }>;
};

const SHOWN_AT_FIRST = 6;
/** An inner block's ID says which copy it belongs to, and is the same every time that copy is made. */
export const innerId = (instanceId: string, nodeId: string) => `${instanceId}-${nodeId}`;

export const macroHandle = (side: 'in' | 'out', port: Pick<MacroPort, 'nodeId' | 'handle'>) => `${side}:${port.nodeId}:${port.handle}`;
/** The inner block and handle behind a handle of a closed reusable block. */
export function innerHandle(handle: string | null | undefined): { nodeId: string; handle: string } | null {
  const match = /^(?:in|out):(.+):([^:]+)$/.exec(handle ?? '');
  return match ? { nodeId: match[1], handle: match[2] } : null;
}

/** `Slope text`, or `Slope 2 text` when there are more blocks of that name. */
function labels(nodes: readonly StudioNode[]): Map<string, string> {
  const seen = new Map<string, number>();
  return new Map(nodes.map((node) => {
    const count = (seen.get(node.data.name) ?? 0) + 1;
    seen.set(node.data.name, count);
    return [node.id, count > 1 ? `${node.data.name} ${count}` : node.data.name];
  }));
}

export function macroChoice(ids: ReadonlySet<string>, nodes: readonly StudioNode[], edges: readonly StudioEdge[], catalog: ReadonlyMap<string, ComponentDefinition>, current?: Macro): MacroChoice {
  const own = nodes.filter((node) => ids.has(node.id));
  const names = labels(own);
  const several = own.filter((node) => Object.keys(node.data.parameters).length).length > 1;
  const into = (node: StudioNode, port: string) => edges.filter((edge) => edge.target === node.id && (edge.targetHandle ?? 'object') === port);
  const from = (node: StudioNode, port: string) => edges.filter((edge) => edge.source === node.id && (edge.sourceHandle ?? 'object') === port);
  const chosen = <T extends { nodeId: string }>(list: T[] | undefined, nodeId: string, same: (item: T) => boolean) => list?.find((item) => item.nodeId === nodeId && same(item));
  let shown = 0;
  return {
    parameters: own.flatMap((node) => {
      const component = catalog.get(node.data.componentId);
      return Object.entries(component?.parameters ?? {}).map(([name, spec]) => {
        const value = node.data.parameters[name] ?? spec.default;
        const title = parameterPresentation(component?.presentation, name, spec).label;
        const before = chosen(current?.parameters, node.id, (item) => item.name === name);
        // What the author has set is what the next one will want to set.
        const changed = !current && JSON.stringify(value) !== JSON.stringify(spec.default) && !isTimelineAnimation(node.data) && shown < SHOWN_AT_FIRST;
        if (changed) shown += 1;
        return { nodeId: node.id, name, label: before?.label ?? (several ? `${names.get(node.id)} ${title.toLowerCase()}` : title).slice(0, 80), default: before?.default ?? value, on: Boolean(before) || changed };
      });
    }),
    inputs: own.flatMap((node) => node.data.inputs.flatMap((port) => {
      const wires = into(node, port.id);
      if (wires.some((edge) => ids.has(edge.source)) && !port.multiple) return [];
      const before = chosen(current?.inputs, node.id, (item) => item.handle === port.id);
      return [{ nodeId: node.id, handle: port.id, label: before?.label ?? `${names.get(node.id)} ${port.label.toLowerCase()}`.slice(0, 80),
        on: current ? Boolean(before) : wires.some((edge) => !ids.has(edge.source)) || Boolean(port.required && !wires.length) }];
    })),
    outputs: own.filter((node) => !isTimelineAnimation(node.data)).flatMap((node) => node.data.outputs.map((port) => {
      const before = chosen(current?.outputs, node.id, (item) => item.handle === port.id);
      return { nodeId: node.id, handle: port.id, label: before?.label ?? (node.data.outputs.length > 1 ? `${names.get(node.id)} ${port.label.toLowerCase()}` : names.get(node.id)!).slice(0, 80),
        on: current ? Boolean(before) : from(node, port.id).some((edge) => !ids.has(edge.target)) };
    })),
  };
}

export function chosenMacro(choice: MacroChoice, sourceId?: string | null): Macro {
  const pick = <T extends { on: boolean; label: string }>(items: T[]) => items.filter((item) => item.on && item.label.trim()).map((item) => {
    const { on, ...rest } = item;
    void on;
    return { ...rest, label: item.label.trim() };
  });
  return { ...(sourceId ? { sourceId } : {}), parameters: pick(choice.parameters), inputs: pick(choice.inputs), outputs: pick(choice.outputs) };
}

export function remapMacro(macro: Macro, ids: ReadonlyMap<string, string>): Macro {
  const move = <T extends { nodeId: string }>(items: T[]) => items.flatMap((item) => ids.has(item.nodeId) ? [{ ...item, nodeId: ids.get(item.nodeId)! }] : []);
  return { ...macro, parameters: move(macro.parameters), inputs: move(macro.inputs), outputs: move(macro.outputs) };
}

/** The inner blocks with what they are connected to among themselves. What they are set to now is what a copy starts with. */
export function macroGraph(chapter: Chapter, graph: ProjectGraph, timeline: readonly TimelineEvent[]): { graph: ProjectGraph; timeline: TimelineEvent[]; macro: Macro } {
  const ids = new Set(chapter.nodeIds);
  // Inside the saved block the IDs are short again, so a copy of a copy does not get longer and longer ones.
  const short = new Map(chapter.nodeIds.map((id) => [id, id.startsWith(`${chapter.id}-`) ? id.slice(chapter.id.length + 1) : id]));
  const macro = chapter.macro!;
  const nodes = graph.nodes.filter((node) => ids.has(node.id)).map((node) => {
    const bindings = Object.entries(node.bindings ?? {}).flatMap(([key, binding]) => Object.values(binding.sources).every((source) => ids.has(source.nodeId))
      ? [[key, { ...binding, sources: Object.fromEntries(Object.entries(binding.sources).map(([name, source]) => [name, { ...source, nodeId: short.get(source.nodeId)! }])) }] as const] : []);
    const { bindings: own, ...rest } = node;
    void own;
    return { ...rest, id: short.get(node.id)!, ...(bindings.length ? { bindings: Object.fromEntries(bindings) } : {}) };
  });
  const saved = remapMacro(macro, short);
  const valueOf = (nodeId: string, name: string) => nodes.find((node) => node.id === nodeId)?.parameters[name];
  return {
    graph: { ...graph, nodes, edges: graph.edges.filter((edge) => ids.has(edge.source) && ids.has(edge.target)).map((edge) => ({ ...edge, source: short.get(edge.source)!, target: short.get(edge.target)! })) },
    timeline: timeline.filter((event) => ids.has(event.nodeId)).map((event) => ({ ...event, nodeId: short.get(event.nodeId)! })),
    macro: { parameters: saved.parameters.map((item) => ({ ...item, default: valueOf(item.nodeId, item.name) ?? item.default })), inputs: saved.inputs, outputs: saved.outputs },
  };
}

/** Block names as an author knows them: a block inside a reusable one is named with it. */
export function blockNames(nodes: readonly StudioNode[], chapters: readonly Chapter[]): Map<string, string> {
  const owners = chapterByNode(chapters);
  return new Map(nodes.map((node) => {
    const owner = owners.get(node.id);
    return [node.id, owner?.macro ? `${owner.name} › ${node.data.name}` : node.data.name];
  }));
}
