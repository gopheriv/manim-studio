import type { Node } from '@xyflow/react';
import { chapterFrame, chapterTime, contains, type Box } from './chapters';
import { blockSize } from './canvasLayout';
import { macroHandle } from './macros';
import type { Chapter, StudioEdge, StudioNode, TimelineEvent } from './types';

export const FOLDED_HEIGHT = 46;
export const MACRO_WIDTH = 236;
export const MACRO_ROW = 20;
/** A closed reusable block is as wide as a block and has a row for each of its ports. */
export function foldedHeight({ macro }: Chapter): number {
  const rows = macro ? Math.max(macro.inputs.length, macro.outputs.length) : 0;
  return rows ? 34 + rows * MACRO_ROW : FOLDED_HEIGHT;
}
const PREFIX = 'chapter:';
export const chapterNodeId = (chapterId: string) => PREFIX + chapterId;
export const isChapterNode = (nodeId: string) => nodeId.startsWith(PREFIX);

export type ChapterNodeData = { chapter: Chapter; number: number; count: number; folded: boolean; time: [number, number] | null };
export type ChapterNode = Node<ChapterNodeData, 'chapter'>;
export type GraphView = {
  nodes: Array<StudioNode | ChapterNode>;
  /** How far a block is drawn above its saved position, because a folded chapter over it takes less room. */
  lift: ReadonlyMap<string, number>;
};

const boxOf = (node: StudioNode): Box => ({ ...node.position, ...blockSize(node.data) });
const SAME = 1;

/**
 * Chapters stacked above each other share their left and right edges, so the graph reads as rows. They keep their own
 * width when two of them sit side by side, or when a wider frame would take in a block that is not in the chapter.
 */
export function alignFrames(frames: readonly Box[], loose: readonly Box[]): readonly Box[] {
  const rows = [...frames].sort((left, right) => left.y - right.y);
  if (rows.some((box, index) => index > 0 && rows[index - 1].y + rows[index - 1].height > box.y)) return frames;
  const x = Math.min(...frames.map((box) => box.x));
  const right = Math.max(...frames.map((box) => box.x + box.width));
  const wide = frames.map((box) => ({ ...box, x, width: right - x }));
  const overlaps = (one: Box, other: Box) => one.x < other.x + other.width && other.x < one.x + one.width && one.y < other.y + other.height && other.y < one.y + one.height;
  return wide.some((box, index) => loose.some((block) => overlaps(box, block) && !overlaps(frames[index], block))) ? frames : wide;
}

/** New tops for boxes when some of them get shorter: everything below moves up by the freed room, and nothing overlaps. */
export function stack(items: ReadonlyArray<{ box: Box; height: number }>): number[] {
  const tops = items.map((item) => item.box.y);
  const order = items.map((_, index) => index).sort((left, right) => items[left].box.y - items[right].box.y);
  for (const index of order) {
    const { box } = items[index];
    let bottom = -Infinity;
    let newBottom = -Infinity;
    for (const other of order) {
      if (other === index) break;
      const above = items[other].box;
      if (above.y + above.height > box.y + SAME || above.x >= box.x + box.width || box.x >= above.x + above.width) continue;
      bottom = Math.max(bottom, above.y + above.height);
      newBottom = Math.max(newBottom, tops[other] + items[other].height);
    }
    // The room to the nearest box above stays as it was.
    if (bottom > -Infinity) tops[index] = newBottom + box.y - bottom;
  }
  return tops;
}

/**
 * The graph as it is drawn: a frame around each chapter, and one short frame in place of a folded chapter's blocks.
 * Blocks being dragged do not stretch the frame they came from, so they can be dragged out of it.
 */
export function graphView(
  nodes: StudioNode[], chapters: readonly Chapter[], timeline: readonly TimelineEvent[], folded: ReadonlySet<string>, dragging: ReadonlySet<string>,
): GraphView {
  if (!chapters.length) return { nodes, lift: new Map() };
  const byId = new Map(nodes.map((node) => [node.id, node]));
  const frames = chapters.flatMap((chapter, index) => {
    const members = chapter.nodeIds.flatMap((id) => byId.get(id) ?? []);
    const resting = members.filter((node) => !dragging.has(node.id));
    const box = chapterFrame((resting.length ? resting : members).map(boxOf));
    return box ? [{ chapter, number: index + 1, members, box, folded: folded.has(chapter.id) }] : [];
  });
  const owner = new Map(frames.flatMap((frame, index) => frame.members.map((node) => [node.id, index] as const)));
  const loose = nodes.filter((node) => !owner.has(node.id));
  alignFrames(frames.map((frame) => frame.box), loose.filter((node) => !dragging.has(node.id)).map(boxOf))
    .forEach((box, index) => { frames[index].box = box; });
  const lift = new Map<string, number>();
  let tops = frames.map((frame) => frame.box.y);
  if (frames.some((frame) => frame.folded)) {
    tops = stack([
      ...frames.map((frame) => ({ box: frame.box, height: frame.folded ? foldedHeight(frame.chapter) : frame.box.height })),
      ...loose.map((node) => { const box = boxOf(node); return { box, height: box.height }; }),
    ]);
    frames.forEach((frame, index) => frame.members.forEach((node) => lift.set(node.id, frame.box.y - tops[index])));
    loose.forEach((node, index) => lift.set(node.id, node.position.y - tops[frames.length + index]));
  }
  return {
    lift,
    nodes: [
      ...frames.map((frame, index): ChapterNode => ({
        id: chapterNodeId(frame.chapter.id), type: 'chapter', position: { x: frame.box.x, y: tops[index] },
        width: frame.folded && frame.chapter.macro ? Math.min(frame.box.width, MACRO_WIDTH) : frame.box.width, height: frame.folded ? foldedHeight(frame.chapter) : frame.box.height,
        data: { chapter: frame.chapter, number: frame.number, count: frame.members.length, folded: frame.folded, time: chapterTime(frame.chapter, timeline) },
        draggable: frame.folded, selectable: false, deletable: false, connectable: false, focusable: false, zIndex: -1, style: { pointerEvents: 'none' },
      })),
      ...nodes.map((node) => {
        const up = lift.get(node.id) ?? 0;
        const hidden = frames[owner.get(node.id) ?? -1]?.folded ?? false;
        if (!up && !hidden) return node;
        return { ...node, hidden, position: { x: node.position.x, y: node.position.y - up } };
      }),
    ],
  };
}

/** Wires to a folded chapter end on its frame; wires inside it are not drawn, and parallel ones are drawn once. */
export function edgeView(edges: StudioEdge[], chapters: readonly Chapter[], folded: ReadonlySet<string>): StudioEdge[] {
  const hidden = new Map(chapters.filter((chapter) => folded.has(chapter.id)).flatMap((chapter) => chapter.nodeIds.map((id) => [id, chapterNodeId(chapter.id)] as const)));
  const ports = new Set(chapters.flatMap(({ macro }) => macro ? [...macro.inputs.map((port) => macroHandle('in', port)), ...macro.outputs.map((port) => macroHandle('out', port))] : []));
  const handleOf = (side: 'in' | 'out', nodeId: string, handle: string | null | undefined) => {
    const own = macroHandle(side, { nodeId, handle: handle ?? 'object' });
    return ports.has(own) ? own : side;
  };
  const seen = new Set<string>();
  return edges.flatMap((edge) => {
    const from = hidden.get(edge.source);
    const to = hidden.get(edge.target);
    const [out, into] = [from && handleOf('out', edge.source, edge.sourceHandle), to && handleOf('in', edge.target, edge.targetHandle)];
    if (!from && !to) return [{ ...edge, type: 'wire', animated: false }];
    const pair = `${from ?? edge.source}|${out ?? ''}|${to ?? edge.target}|${into ?? ''}`;
    if (from === to || seen.has(pair)) return [];
    seen.add(pair);
    return [{
      ...edge, type: 'wire', animated: false,
      ...(from ? { source: from, sourceHandle: out } : {}), ...(to ? { target: to, targetHandle: into } : {}),
    }];
  });
}

/** The chapter each dropped block now belongs to: the frame its middle is in, or none when it left its own. */
export function dropTargets(nodes: readonly StudioNode[], chapters: readonly Chapter[], dropped: ReadonlySet<string>, folded: ReadonlySet<string>): Array<{ nodeId: string; chapterId: string | null }> {
  const byId = new Map(nodes.map((node) => [node.id, node]));
  const boxed = chapters.flatMap((chapter) => {
    const box = chapterFrame(chapter.nodeIds.filter((id) => !dropped.has(id)).flatMap((id) => byId.get(id) ?? []).map(boxOf));
    return box ? [{ chapter, box }] : [];
  });
  const owned = new Set(chapters.flatMap((chapter) => chapter.nodeIds));
  const wide = alignFrames(boxed.map((frame) => frame.box), nodes.filter((node) => !owned.has(node.id) && !dropped.has(node.id)).map(boxOf));
  const frames = boxed.map((frame, index) => ({ ...frame, box: wide[index] })).filter((frame) => !folded.has(frame.chapter.id));
  return [...dropped].flatMap((nodeId): Array<{ nodeId: string; chapterId: string | null }> => {
    const node = byId.get(nodeId);
    if (!node) return [];
    const box = boxOf(node);
    const [x, y] = [box.x + box.width / 2, box.y + box.height / 2];
    const own = chapters.find((chapter) => chapter.nodeIds.includes(nodeId));
    const inside = frames.find((frame) => contains(frame.box, x, y));
    if (inside) return inside.chapter.id === own?.id ? [] : [{ nodeId, chapterId: inside.chapter.id }];
    // A chapter dragged as a whole keeps its blocks.
    const rest = frames.find((frame) => frame.chapter.id === own?.id);
    return own && rest && !contains(rest.box, x, y, 40) ? [{ nodeId, chapterId: null }] : [];
  });
}
