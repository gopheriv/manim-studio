import { blockSize } from './canvasLayout';
import { chapterByNode, chapterTime } from './chapters';
import { isTimelineAnimation } from './connectionValidation';
import type { Chapter, StudioEdge, StudioNode, TimelineEvent } from './types';

const COLUMN_GAP = 56;
const ROW_GAP = 16;
/** Room for a chapter's frame and title between two groups. */
const GROUP_GAP = 64;
const SWEEPS = 6;

/** The graph is about this much wider than it is high on most screens. */
const SCREEN_RATIO = 1.5;

type Positions = Map<string, { x: number; y: number }>;
type Arranged = { positions: Positions; width: number; height: number };

const size = (node: StudioNode) => blockSize(node.data);

/** How far along the flow each block is: values, then objects after what they are made of, then animations. */
function columnsOf(nodes: readonly StudioNode[], edges: readonly StudioEdge[]): Map<string, number> {
  const sources = new Map(nodes.map((node) => [node.id, edges.filter((edge) => edge.target === node.id).map((edge) => edge.source)]));
  const depth = new Map<string, number>();
  const visit = (id: string, path: ReadonlySet<string>): number => {
    const known = depth.get(id);
    if (known !== undefined) return known;
    if (path.has(id)) return 0;
    const next = new Set(path).add(id);
    const value = Math.max(0, ...sources.get(id)!.map((source) => visit(source, next) + 1));
    depth.set(id, value);
    return value;
  };
  for (const node of nodes) visit(node.id, new Set());
  const animations = new Set(nodes.filter((node) => isTimelineAnimation(node.data)).map((node) => node.id));
  const objects = Math.max(-1, ...nodes.filter((node) => !animations.has(node.id)).map((node) => depth.get(node.id)!));
  // Animations share the columns after the objects; a group of animations comes after its members.
  const order = (id: string): number => 1 + Math.max(-1, ...sources.get(id)!.filter((source) => animations.has(source)).map(order));
  return new Map(nodes.map((node) => [node.id, animations.has(node.id) ? objects + 1 + order(node.id) : depth.get(node.id)!]));
}

/** One group of blocks in columns from its own corner, with few crossing wires. */
function arrange(nodes: readonly StudioNode[], edges: readonly StudioEdge[], starts: ReadonlyMap<string, number>): Arranged {
  const own = new Set(nodes.map((node) => node.id));
  const wires = edges.filter((edge) => own.has(edge.source) && own.has(edge.target));
  const column = columnsOf(nodes, wires);
  const byId = new Map(nodes.map((node) => [node.id, node]));
  // When a block is first needed: its own event, or the first event of what it feeds.
  const needed = new Map<string, number>();
  const firstUse = (id: string, path: ReadonlySet<string>): number => {
    if (path.has(id)) return Infinity;
    const known = needed.get(id);
    if (known !== undefined) return known;
    const next = new Set(path).add(id);
    const value = Math.min(starts.get(id) ?? Infinity, ...wires.filter((edge) => edge.source === id).map((edge) => firstUse(edge.target, next)));
    needed.set(id, value);
    return value;
  };
  for (const node of nodes) firstUse(node.id, new Set());
  const compare = (left: string, right: string) => {
    const [a, b] = [needed.get(left)!, needed.get(right)!];
    return a === b ? (left < right ? -1 : left > right ? 1 : 0) : a - b;
  };
  const columns: string[][] = [];
  for (const id of [...own].sort(compare)) (columns[column.get(id)!] ??= []).push(id);
  const filled = columns.filter((items) => items?.length);

  const neighbours = new Map([...own].map((id) => [id, { before: [] as string[], after: [] as string[] }]));
  for (const { source, target } of wires) { neighbours.get(source)!.after.push(target); neighbours.get(target)!.before.push(source); }
  const crossings = () => {
    const row = new Map(filled.flatMap((items) => items.map((id, index) => [id, index] as const)));
    let count = 0;
    for (let i = 0; i < wires.length; i += 1) for (let j = i + 1; j < wires.length; j += 1) {
      const [a, b] = [wires[i], wires[j]];
      if (column.get(a.source) !== column.get(b.source) || column.get(a.target) !== column.get(b.target)) continue;
      if ((row.get(a.source)! - row.get(b.source)!) * (row.get(a.target)! - row.get(b.target)!) < 0) count += 1;
    }
    return count;
  };
  let best = filled.map((items) => [...items]);
  let fewest = crossings();
  for (let sweep = 0; sweep < SWEEPS && fewest > 0; sweep += 1) {
    const forward = sweep % 2 === 0;
    const place = new Map(filled.flatMap((items) => items.map((id, index) => [id, (index + 0.5) / items.length] as const)));
    for (const items of forward ? filled : [...filled].reverse()) {
      const weight = new Map(items.map((id, index) => {
        const linked = neighbours.get(id)![forward ? 'before' : 'after'];
        return [id, linked.length ? linked.reduce((sum, other) => sum + place.get(other)!, 0) / linked.length : (index + 0.5) / items.length];
      }));
      items.sort((left, right) => weight.get(left)! - weight.get(right)! || compare(left, right));
      items.forEach((id, index) => place.set(id, (index + 0.5) / items.length));
    }
    const count = crossings();
    if (count < fewest) { fewest = count; best = filled.map((items) => [...items]); }
  }

  const positions: Positions = new Map();
  let x = 0;
  let height = 0;
  for (const items of best) {
    let bottom = 0;
    // Beside the middle of what feeds it when there is room, otherwise below the block above.
    for (const id of items) {
      const feeds = neighbours.get(id)!.before.filter((other) => positions.has(other));
      const middle = feeds.length ? feeds.reduce((sum, other) => sum + positions.get(other)!.y + size(byId.get(other)!).height / 2, 0) / feeds.length : 0;
      const y = Math.max(bottom, feeds.length ? Math.round(middle - size(byId.get(id)!).height / 2) : 0);
      positions.set(id, { x, y });
      bottom = y + size(byId.get(id)!).height + ROW_GAP;
    }
    height = Math.max(height, bottom - ROW_GAP);
    x += Math.max(...items.map((id) => size(byId.get(id)!).width)) + COLUMN_GAP;
  }
  return { positions, width: x - COLUMN_GAP, height };
}

/** Groups below each other, or in a few such rows side by side when one alone would be too tall to read on a screen. */
function shelve(groups: readonly Arranged[]): Array<{ x: number; y: number }> {
  let best: { size: number; corners: Array<{ x: number; y: number }> } | null = null;
  const tall = groups.reduce((sum, group) => sum + group.height + GROUP_GAP, 0);
  for (let count = 1; count <= groups.length; count += 1) {
    const limit = Math.max(tall / count, ...groups.map((group) => group.height + GROUP_GAP));
    const corners: Array<{ x: number; y: number }> = [];
    let [x, y, width, height] = [0, 0, 0, 0];
    for (const group of groups) {
      if (y > 0 && y + group.height + GROUP_GAP > limit + 1) { x += width + GROUP_GAP; y = 0; width = 0; }
      corners.push({ x, y });
      y += group.height + GROUP_GAP;
      width = Math.max(width, group.width);
      height = Math.max(height, y);
    }
    const size = Math.max((x + width) / SCREEN_RATIO, height);
    if (!best || size < best.size - 1) best = { size, corners };
  }
  return best?.corners ?? [];
}

/**
 * Positions for a clean graph, left to right: values, objects, animations. Chapters stay together, in the order they
 * play: down, then on to the next row beside it. Blocks outside them come first. The same scene always gives the same layout.
 */
export function tidyGraph(nodes: readonly StudioNode[], edges: readonly StudioEdge[], chapters: readonly Chapter[], timeline: readonly TimelineEvent[]): Positions {
  const result: Positions = new Map();
  if (!nodes.length) return result;
  const owner = chapterByNode(chapters);
  const starts = new Map(timeline.map((event) => [event.nodeId, event.start]));
  const rank = new Map(chapters.map((chapter, index) => [chapter.id, { time: chapterTime(chapter, timeline)?.[0] ?? Infinity, index }]));
  const ordered = [...chapters].sort((left, right) => {
    const [a, b] = [rank.get(left.id)!, rank.get(right.id)!];
    return a.time === b.time ? a.index - b.index : a.time - b.time;
  });
  const groups = [nodes.filter((node) => !owner.has(node.id)), ...ordered.map((chapter) => nodes.filter((node) => owner.get(node.id)?.id === chapter.id))].filter((group) => group.length);
  const left = Math.min(...nodes.map((node) => node.position.x));
  const top = Math.min(...nodes.map((node) => node.position.y));
  const arranged = groups.map((group) => arrange(group, edges, starts));
  const corners = shelve(arranged);
  arranged.forEach(({ positions }, index) => {
    for (const [id, position] of positions) result.set(id, { x: left + corners[index].x + position.x, y: top + corners[index].y + position.y });
  });
  return result;
}
