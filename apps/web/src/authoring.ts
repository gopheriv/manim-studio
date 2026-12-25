import type { NodeLink } from './store';
import type { Chapter, ComponentDefinition, PortDefinition, StudioEdge, StudioNode, TimelineEvent, ValidationIssue } from './types';
import { blockSize, clearOffset } from './canvasLayout';
import { showWithOptions } from './connectionSuggestions';
import { chapterByNode, chapterFrame, type Box } from './chapters';
import { animationGroupOwners, isAnimationGroupInput, isPortConnectionCompatible, isTimelineAnimation } from './connectionValidation';
import { matchesWords, type Library } from './blockLibrary';

type Graph = { nodes: StudioNode[]; edges: StudioEdge[]; timeline: TimelineEvent[]; chapters: Chapter[] };

const COLUMN_GAP = 44;
const GROUP_LIMIT = 12;
const eventEnd = (event: TimelineEvent) => event.start + event.duration;
export const sceneEnd = (timeline: readonly TimelineEvent[]) => timeline.reduce((end, event) => Math.max(end, eventEnd(event)), 0);

/** The animations an "Animate" menu offers, in the order an object usually goes through them. */
export const ANIMATE_WITH = [
  { id: 'animation.create', label: 'Create' },
  { id: 'animation.write', label: 'Write' },
  { id: 'animation.fade_in', label: 'Fade in' },
  { id: 'animation.shift', label: 'Move' },
  { id: 'animation.scale', label: 'Scale' },
  { id: 'animation.fade_out', label: 'Fade out' },
] as const;
/** The new object takes the old one's place, so it can be animated next. */
export const TRANSFORM = 'animation.replacement_transform';

/**
 * The wires that join a new block to the selected ones. Each selected block feeds the first free input it fits, required
 * inputs first. When none fits, the new block feeds a required input that a selected block is still waiting for.
 */
export function smartLinks(component: ComponentDefinition, selected: readonly StudioNode[], nodes: StudioNode[], edges: StudioEdge[]): NodeLink[] {
  const ports = [...component.inputs].sort((left, right) => Number(Boolean(right.required)) - Number(Boolean(left.required)));
  const owners = animationGroupOwners(nodes, edges);
  const used = new Map<string, number>();
  const links: NodeLink[] = [];
  const takes = (port: PortDefinition, node: StudioNode) => {
    const count = used.get(port.id) ?? 0;
    if (count > 0 && !port.multiple) return false;
    return !isAnimationGroupInput(port) || (count < GROUP_LIMIT && !owners.has(node.id));
  };
  for (const node of selected) {
    for (const port of ports) {
      const output = takes(port, node) ? node.data.outputs.find((item) => isPortConnectionCompatible(item, port)) : undefined;
      if (!output) continue;
      links.push({ nodeId: node.id, handleId: output.id, handleType: 'source', portId: port.id });
      used.set(port.id, (used.get(port.id) ?? 0) + 1);
      break;
    }
  }
  if (links.length) return links;
  const connected = new Set(edges.map((edge) => `${edge.target}/${edge.targetHandle ?? 'object'}`));
  for (const node of selected) {
    for (const input of node.data.inputs) {
      if (!input.required || connected.has(`${node.id}/${input.id}`)) continue;
      const output = component.outputs.find((item) => isPortConnectionCompatible(item, input));
      if (output) return [{ nodeId: node.id, handleId: input.id, handleType: 'target', portId: output.id }];
    }
  }
  return [];
}

/** When the animations of these blocks are over, or null when nothing animates them. */
export function lastEventEnd(ids: ReadonlySet<string>, { nodes, edges, timeline }: Pick<Graph, 'nodes' | 'edges' | 'timeline'>): number | null {
  const owners = animationGroupOwners(nodes, edges);
  const events = new Map(timeline.map((event) => [event.nodeId, event]));
  let end: number | null = null;
  for (const edge of edges) {
    if (!ids.has(edge.source)) continue;
    let animation: string | undefined = edge.target;
    while (animation && !events.has(animation)) animation = owners.get(animation);
    const event = animation ? events.get(animation) : undefined;
    if (event) end = Math.max(end ?? 0, eventEnd(event));
  }
  return end;
}

/**
 * When a new animation of these blocks starts: after what already animates them, and not before the time cursor. A
 * cursor that was never moved says nothing, so a first animation then goes to the end of the scene.
 */
export function startAfter(ids: ReadonlySet<string>, graph: Pick<Graph, 'nodes' | 'edges' | 'timeline'>, playhead: number): number {
  const cursor = Math.round(playhead * 100) / 100;
  const busyUntil = lastEventEnd(ids, graph);
  if (busyUntil !== null) return Math.max(busyUntil, cursor);
  return cursor > 0 ? cursor : sceneEnd(graph.timeline);
}

/** When a new block's animation runs. A group takes the place of the animations it is made of. */
export function planTime(component: ComponentDefinition, links: readonly NodeLink[], graph: Pick<Graph, 'nodes' | 'edges' | 'timeline'>, playhead: number): { start?: number; duration?: number } {
  if (!isTimelineAnimation(component)) return {};
  const ids = new Set(links.map((link) => link.nodeId));
  if (component.inputs.some(isAnimationGroupInput)) {
    const members = graph.timeline.filter((event) => ids.has(event.nodeId));
    if (!members.length) return {};
    const start = Math.min(...members.map((event) => event.start));
    const lasts = component.kind === 'animation_succession' ? members.reduce((sum, event) => sum + event.duration, 0) : Math.max(...members.map(eventEnd)) - start;
    return { start, duration: Math.round(lasts * 1000) / 1000 };
  }
  return ids.size ? { start: startAfter(ids, graph, playhead) } : {};
}

const LEAVES = new Set(['animation.fade_out', 'animation.uncreate', 'animation.shrink_to_center']);
/**
 * Where the time cursor goes after an animation was added: to its end, where its result is on the stage. It stays when
 * the animation is not the last of the scene, or takes its object away.
 */
export function cursorAfter(component: Pick<ComponentDefinition, 'id'>, nodeId: string, before: readonly TimelineEvent[], after: readonly TimelineEvent[]): number | null {
  const event = after.find((item) => item.nodeId === nodeId);
  return event && !LEAVES.has(component.id) && eventEnd(event) > sceneEnd(before) ? eventEnd(event) : null;
}

const boxOf = (node: StudioNode): Box => ({ ...node.position, ...blockSize(node.data) });

/** Beside the blocks it is wired to: right of what feeds it, left of what it feeds, and clear of everything else. */
export function placeBeside(component: ComponentDefinition, links: readonly NodeLink[], { nodes, chapters }: Pick<Graph, 'nodes' | 'chapters'>): { x: number; y: number } | null {
  const joined = nodes.filter((node) => links.some((link) => link.nodeId === node.id)).map(boxOf);
  if (!joined.length) return null;
  const size = blockSize({ executionBehavior: component.executionBehavior, category: component.category, kind: component.kind, inputs: component.inputs, outputs: component.outputs });
  const box: Box = {
    x: links[0].handleType === 'source' ? Math.max(...joined.map((item) => item.x + item.width)) + COLUMN_GAP : Math.min(...joined.map((item) => item.x)) - COLUMN_GAP - size.width,
    y: Math.min(...joined.map((item) => item.y)), ...size,
  };
  const own = chapterByNode(chapters).get(links[0].nodeId);
  const frames = chapters.filter((chapter) => chapter.id !== own?.id)
    .map((chapter) => chapterFrame(nodes.filter((node) => chapter.nodeIds.includes(node.id)).map(boxOf))).filter((frame): frame is Box => frame !== null);
  const offset = clearOffset([box], [...nodes.map(boxOf), ...frames]);
  return { x: box.x + offset.x, y: box.y + offset.y };
}

export type RankedBlock = { component: ComponentDefinition; links: NodeLink[] };

/** Blocks for the quick-add list: those that fit the selection first, then named matches, pinned and recent ones. */
export function rankBlocks(components: readonly ComponentDefinition[], query: string, selected: readonly StudioNode[], graph: Pick<Graph, 'nodes' | 'edges'>, library: Library, limit = 40): RankedBlock[] {
  const words = query.toLowerCase().split(/\s+/).filter(Boolean);
  const shows = showWithOptions(components as ComponentDefinition[], selected[0]?.data.category ?? '').map((component) => component.id);
  return components.filter((component) => matchesWords(component, words)).map((component, index) => {
    const links = smartLinks(component, selected, graph.nodes, graph.edges);
    const name = component.name.toLowerCase();
    const recent = library.recent.indexOf(component.id);
    const named = words.length > 0 && words.every((word) => name.includes(word));
    const order = [
      named && name.startsWith(words[0]) ? 0 : named ? 1 : 2,
      links.length ? 0 : 1,
      links.length && shows.includes(component.id) ? shows.indexOf(component.id) : shows.length,
      library.pinned.includes(component.id) ? 0 : 1,
      recent < 0 ? library.recent.length : recent,
      index,
    ];
    return { component, links, order };
  }).sort((left, right) => { for (let i = 0; i < left.order.length; i += 1) if (left.order[i] !== right.order[i]) return left.order[i] - right.order[i]; return 0; })
    .slice(0, limit).map(({ component, links }) => ({ component, links }));
}

const OVERLAPS = new Set(['timeline.resource_conflict', 'timeline.composition_unsupported', 'timeline.camera_overlap', 'timeline.camera_composition']);
export const isOverlap = (issue: Pick<ValidationIssue, 'code'>) => OVERLAPS.has(issue.code);

/** Moves the later action of each clash to the end of the earlier one. What follows moves along, so the order stays. */
export function staggerOnce(timeline: readonly TimelineEvent[], issues: readonly ValidationIssue[]): TimelineEvent[] {
  let events = [...timeline];
  for (const issue of issues) {
    const later = isOverlap(issue) ? events.find((event) => event.id === issue.eventId) : undefined;
    if (!later) continue;
    const others = issue.relatedEventId ? events.filter((event) => event.id === issue.relatedEventId)
      : events.filter((event) => event.id !== later.id && event.start < eventEnd(later) && eventEnd(event) > later.start);
    const start = Math.max(later.start, ...others.map(eventEnd));
    const shift = start - later.start;
    if (shift <= 0) continue;
    const follows = (event: TimelineEvent) => event.id === later.id || event.start >= eventEnd(later) - 1e-9;
    events = events.map((event) => follows(event) ? { ...event, start: Math.round((event.start + shift) * 1000) / 1000 } : event);
  }
  return events;
}

/** Staggers until the check finds no more overlaps. Null when it cannot be solved by moving events. */
export async function staggerAll(timeline: readonly TimelineEvent[], issues: readonly ValidationIssue[], check: (timeline: TimelineEvent[]) => Promise<ValidationIssue[]>): Promise<TimelineEvent[] | null> {
  let events = [...timeline];
  let found = issues.filter(isOverlap);
  for (let round = 0; found.length && round < 12; round += 1) {
    const next = staggerOnce(events, found);
    if (next.every((event, index) => event.start === events[index].start)) return null;
    events = next;
    found = (await check(events)).filter(isOverlap);
  }
  return found.length ? null : events;
}
