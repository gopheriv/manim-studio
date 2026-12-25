import { bypassedNodes } from './bypass';
import { showWithOptions } from './connectionSuggestions';
import { animationGroupOwners, connectable, isPortConnectionCompatible, isTimelineAnimation } from './connectionValidation';
import { isOverlap } from './authoring';
import { chapterByNode } from './chapters';
import { blockNames } from './macros';
import { componentMapFor } from './store';
import type { Chapter, ComponentDefinition, FormulaEngine, PortDefinition, RenderBackend, SceneRequirements, StudioEdge, StudioNode, TimelineEvent, ValidationIssue } from './types';

export type HealthFix =
  | { kind: 'show'; nodeId: string; componentId: string }
  | { kind: 'schedule'; nodeId: string; at: 'playhead' | 'end' }
  | { kind: 'port'; nodeId: string; portId: string }
  | { kind: 'connect'; from: string; sourceHandle: string; to: string; targetHandle: string }
  | { kind: 'add'; componentId: string; outputId: string; to: string; portId: string }
  | { kind: 'jump'; issue: ValidationIssue }
  | { kind: 'stagger' }
  | { kind: 'formulas' }
  | { kind: 'backend'; backend: RenderBackend }
  | { kind: 'unmute' };
export type HealthItem = {
  key: string;
  /** 'bad' stops a render, 'warn' makes the video different from what was built, 'note' is something to remember. */
  level: 'bad' | 'warn' | 'note';
  text: string;
  nodeId?: string;
  /** The chapter of the block, so that the points of a large graph come chapter by chapter. */
  chapter?: string;
  fixes: Array<{ label: string; fix: HealthFix }>;
};

const drawsSomething = (node: StudioNode) => !isTimelineAnimation(node.data) && node.data.outputs.some((port) => port.type === 'mobject' || port.type === 'axes');

/** Visual blocks that no animation shows and no other block uses. They are not in the video. */
export function orphanBlocks(nodes: readonly StudioNode[], edges: readonly StudioEdge[]): StudioNode[] {
  const checks = new Set(nodes.filter((node) => node.data.category === 'Control').map((node) => node.id));
  const used = new Set(edges.filter((edge) => !checks.has(edge.target)).map((edge) => edge.source));
  return nodes.filter((node) => drawsSomething(node) && !used.has(node.id));
}

const USUAL_PROVIDERS = ['geometry.axes', 'reactive.scalar_tracker'];
/** The block to add for an input that only a certain kind of block fits, such as Axes for a graph. Null where any object will do. */
export function providerFor(components: readonly ComponentDefinition[], port: PortDefinition): { component: ComponentDefinition; outputId: string } | null {
  if (port.type === 'animation' || (port.type === 'mobject' && !port.requiresCapabilities?.length)) return null;
  const usual = USUAL_PROVIDERS.map((id) => components.find((component) => component.id === id)).filter((component) => component !== undefined);
  for (const component of [...usual, ...components]) {
    const output = component.inputs.some((input) => input.required) ? undefined : component.outputs.find((item) => isPortConnectionCompatible(item, port));
    if (output) return { component, outputId: output.id };
  }
  return null;
}

/** The first step to a scene with something in it. Without a `fix` it is to add a block. */
export type SceneStart = { title: string; text: string; label: string; fix?: HealthFix };

/** What to do next while nothing is on the timeline, so that the stage does not stay empty without a word. */
export function sceneStart(nodes: readonly StudioNode[], edges: readonly StudioEdge[], timeline: readonly TimelineEvent[], health: readonly HealthItem[]): SceneStart | null {
  if (timeline.length) return null;
  if (!nodes.length) return { title: 'This scene is empty', text: 'Pick a block such as Circle, Text or Function Graph.', label: 'Add a block' };
  for (const { fixes, text, nodeId } of health) {
    const step = fixes.find(({ fix }) => fix.kind === 'connect' || fix.kind === 'add');
    if (step) return { title: text.replace(/\.$/, ''), text: 'It can be drawn once that is there.', label: step.label, fix: step.fix };
    if (nodeId && fixes.some(({ fix }) => fix.kind === 'port')) return null;
  }
  const waiting = orphanBlocks(nodes, edges)[0];
  const show = health.flatMap(({ fixes }) => fixes).find(({ fix }) => fix.kind === 'show' && fix.nodeId === waiting?.id);
  return waiting && show ? { title: `${waiting.data.name} is not in the video yet`, text: 'Show it to draw it on the stage. The timeline below sets when.', label: `Show ${waiting.data.name}`, fix: show.fix } : null;
}

const LEVELS = { bad: 0, warn: 1, note: 2 };
/** Reported here from the graph itself, at once, so the slower check does not repeat them. */
const OWN_CODES = new Set(['port.required', 'timeline.missing_event']);

/** What an author should know before rendering, most serious first, each with a way to put it right. */
export function findHealth({ nodes, edges, timeline, chapters = [], components, issues, requirements, renderer }: {
  chapters?: readonly Chapter[]; nodes: StudioNode[]; edges: StudioEdge[]; timeline: TimelineEvent[]; components: ComponentDefinition[];
  /** The API's own check of this exact scene; empty while it is on its way. */
  issues: readonly ValidationIssue[];
  requirements: SceneRequirements | null;
  renderer: { backend: RenderBackend; opengl: boolean; tex: boolean | null; formulas: FormulaEngine };
}): HealthItem[] {
  const gone = bypassedNodes(nodes, edges);
  const live = nodes.filter((node) => !gone.has(node.id));
  const wires = edges.filter((edge) => !gone.has(edge.source) && !gone.has(edge.target));
  const names = blockNames(nodes, chapters);
  const nameOf = (node: StudioNode) => names.get(node.id) ?? node.data.name;
  const items: HealthItem[] = [];

  const connected = new Set(wires.map((edge) => `${edge.target}/${edge.targetHandle ?? 'object'}`));
  for (const node of live) {
    for (const port of node.data.inputs) {
      if (!port.required || connected.has(`${node.id}/${port.id}`)) continue;
      // With a single block that fits there is nothing to choose.
      const fitting = connectable(live, wires, node.id, port.id);
      const only: HealthItem['fixes'] = fitting.length === 1
        ? [{ label: `Connect ${fitting[0].node.data.name}`, fix: { kind: 'connect', from: fitting[0].node.id, sourceHandle: fitting[0].sourceHandle, to: node.id, targetHandle: port.id } }] : [];
      const provider = fitting.length ? null : providerFor(components, port);
      if (provider) only.push({ label: `Add ${provider.component.name}`, fix: { kind: 'add', componentId: provider.component.id, outputId: provider.outputId, to: node.id, portId: port.id } });
      items.push({ key: `port:${node.id}:${port.id}`, level: 'bad', nodeId: node.id, text: `${nameOf(node)} needs ${port.label}.`,
        fixes: [...only, { label: 'Jump to port', fix: { kind: 'port', nodeId: node.id, portId: port.id } }] });
    }
  }

  const seen = new Set<string>();
  for (const clash of issues.filter(isOverlap)) {
    const key = `clash:${[clash.eventId, clash.relatedEventId].sort().join(':')}`;
    if (seen.has(key)) continue;
    seen.add(key);
    const other = timeline.find((event) => event.id === clash.relatedEventId);
    items.push({ key, level: 'bad', nodeId: clash.nodeId ?? undefined,
      text: other && clash.nodeId ? `${names.get(other.nodeId)} and ${names.get(clash.nodeId)} change the same thing at ${(clash.start ?? 0).toFixed(2)} s.` : clash.message,
      fixes: [{ label: 'Stagger automatically', fix: { kind: 'stagger' } }, { label: 'Show', fix: { kind: 'jump', issue: clash } }] });
  }
  for (const issue of issues) {
    if (isOverlap(issue) || OWN_CODES.has(issue.code)) continue;
    // The message names a block by its ID, which an author never sees.
    const text = issue.message.replace(/'([A-Za-z0-9_-]+)'/g, (whole, id: string) => names.get(id) ?? whole);
    items.push({ key: `issue:${issue.code}:${issue.nodeId ?? issue.edgeId ?? issue.eventId}:${issue.parameters?.join() ?? ''}`, level: 'bad', nodeId: issue.nodeId ?? undefined,
      text: issue.nodeId && !text.includes(names.get(issue.nodeId) ?? '\0') ? `${names.get(issue.nodeId)}: ${text}` : text,
      fixes: issue.nodeId || issue.edgeId || issue.eventId ? [{ label: 'Show', fix: { kind: 'jump', issue } }] : [] });
  }

  const tex = requirements?.texNodeIds ?? [];
  if (tex.length && renderer.tex === false && renderer.formulas === 'latex') {
    items.push({ key: 'tex', level: 'bad', nodeId: tex[0], text: `${tex.length === 1 ? `${names.get(tex[0]) ?? 'One block'} needs` : `${tex.length} blocks need`} LaTeX, which this renderer does not have.`,
      fixes: [{ label: 'Use built-in formulas', fix: { kind: 'formulas' } }] });
  }
  const cairoOnly = requirements?.unsupportedOpenglNodeIds ?? [];
  if (cairoOnly.length && renderer.backend === 'opengl') {
    items.push({ key: 'cairo-only', level: 'bad', nodeId: cairoOnly[0], text: `${names.get(cairoOnly[0]) ?? 'One block'} cannot be drawn on the graphics card.`,
      fixes: [{ label: 'Use Cairo', fix: { kind: 'backend', backend: 'cairo' } }] });
  }

  const owners = animationGroupOwners(nodes, edges);
  const scheduled = new Set(timeline.map((event) => event.nodeId));
  for (const node of live) {
    if (!isTimelineAnimation(node.data) || owners.has(node.id) || scheduled.has(node.id)) continue;
    items.push({ key: `time:${node.id}`, level: 'bad', nodeId: node.id, text: `${nameOf(node)} is not on the timeline.`,
      fixes: [{ label: 'Schedule at the cursor', fix: { kind: 'schedule', nodeId: node.id, at: 'playhead' } }, { label: 'At the end', fix: { kind: 'schedule', nodeId: node.id, at: 'end' } }] });
  }

  for (const node of orphanBlocks(live, wires)) {
    items.push({ key: `orphan:${node.id}`, level: 'warn', nodeId: node.id, text: `${nameOf(node)} is never shown, so it is not in the video.`,
      fixes: showWithOptions(components, node.data.category).slice(0, 2)
        .map((component, index) => ({ label: `${index ? '' : 'Animate with '}${component.name}`, fix: { kind: 'show', nodeId: node.id, componentId: component.id } })) });
  }
  const catalog = componentMapFor(components);
  const heavy = live.find((node) => catalog.get(node.data.componentId)?.capabilities?.costHint === 'heavy');
  if (heavy && requirements?.needs3d && renderer.backend === 'cairo' && renderer.opengl && !cairoOnly.length) {
    items.push({ key: 'slow', level: 'warn', nodeId: heavy.id, text: `${heavy.data.name} is slow to draw without the graphics card.`,
      fixes: [{ label: 'Use the graphics card', fix: { kind: 'backend', backend: 'opengl' } }] });
  }
  if (gone.size) {
    const solo = nodes.filter((node) => node.data.bypass === 'solo').length;
    items.push({ key: 'bypass', level: 'note', text: solo ? `Solo is on: ${gone.size} of ${nodes.length} blocks are left out of the video.` : `${gone.size} block${gone.size === 1 ? ' is' : 's are'} muted and left out of the video.`,
      fixes: [{ label: solo ? 'Turn solo off' : 'Unmute all', fix: { kind: 'unmute' } }] });
  }
  const owner = chapterByNode(chapters);
  const order = new Map(chapters.map((chapter, index) => [chapter.id, index]));
  return items.map((item, index) => {
    const chapter = item.nodeId ? owner.get(item.nodeId) : undefined;
    return { item: chapter ? { ...item, chapter: chapter.name } : item, index, place: chapter ? order.get(chapter.id)! : chapters.length };
  }).sort((left, right) => LEVELS[left.item.level] - LEVELS[right.item.level] || left.place - right.place || left.index - right.index).map(({ item }) => item);
}

/** What to show for a point: the input that is empty, the moment of a clash, or else the block. Null where the point is about the whole scene. */
export function problemFocus({ fixes, nodeId }: HealthItem): ValidationIssue | null {
  for (const { fix } of fixes) {
    if (fix.kind === 'jump') return fix.issue;
    if (fix.kind === 'port') return { code: 'port.required', message: '', nodeId: fix.nodeId, portId: fix.portId };
  }
  return nodeId ? { code: 'scene.check', message: '', nodeId } : null;
}
