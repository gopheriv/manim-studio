import { chapterFrame, type Box } from './chapters';
import { isTimelineAnimation } from './connectionValidation';
import type { Chapter, StudioNode, StudioNodeData } from './types';

export type MinimapSize = { width: number; height: number };

const MINIMAP: MinimapSize = { width: 200, height: 150 };
const SMALL_MINIMAP: MinimapSize = { width: 112, height: 84 };

/**
 * The minimap for a canvas of this size in pixels: smaller beside the stage, and none where it would cover a large
 * share of the graph.
 */
export function minimapSize(canvasWidth: number, canvasHeight: number): MinimapSize | null {
  if (canvasWidth < 300 || canvasHeight < 220) return null;
  return canvasWidth < 560 || canvasHeight < 260 ? SMALL_MINIMAP : MINIMAP;
}

/** Fit keeps blocks clear of the tools (right, below and above) and of the minimap (bottom left, 15 px from the edges). */
export function fitViewOptions(minimap: MinimapSize | null) {
  const left: `${number}px` = minimap ? `${minimap.width + 32}px` : '14px';
  return { padding: { top: '44px', left, bottom: '48px', right: '14px' }, maxZoom: 1.1 } as const;
}

const BLOCK = { width: 172, height: 54 };
const ANIMATION_WIDTH = 118;
const PORT_ROOM = 14;

/** The size a block is drawn at. A block with many inputs is taller, so each keeps its own dot. */
export function blockSize(data: Pick<StudioNodeData, 'executionBehavior' | 'category' | 'kind' | 'inputs' | 'outputs'>): { width: number; height: number } {
  const ports = Math.max(data.inputs.length, data.outputs.length);
  return { width: isTimelineAnimation(data) ? ANIMATION_WIDTH : BLOCK.width, height: Math.max(BLOCK.height, 12 + ports * PORT_ROOM) };
}

const GAP = 16;
const DIRECTIONS = [[0, 1], [1, 0], [-1, 0]] as const;

/** How far to move a group of boxes so that none touches a fixed one: the shortest way down, right or left. */
export function clearOffset(moving: readonly Box[], fixed: readonly Box[]): { x: number; y: number } {
  const near = (a: Box, b: Box, dx: number, dy: number) => a.x + dx < b.x + b.width + GAP - 1e-6 && b.x < a.x + dx + a.width + GAP - 1e-6
    && a.y + dy < b.y + b.height + GAP - 1e-6 && b.y < a.y + dy + a.height + GAP - 1e-6;
  let best = { x: 0, y: 0, distance: Number.POSITIVE_INFINITY };
  for (const [dx, dy] of DIRECTIONS) {
    let distance = 0;
    for (let moved = true; moved && distance < best.distance;) {
      moved = false;
      for (const box of moving) {
        for (const other of fixed) {
          if (!near(box, other, dx * distance, dy * distance)) continue;
          distance = dy ? other.y + other.height + GAP - box.y : dx > 0 ? other.x + other.width + GAP - box.x : box.x + box.width + GAP - other.x;
          moved = true;
        }
      }
    }
    if (distance < best.distance) best = { x: dx * distance || 0, y: dy * distance || 0, distance };
  }
  return { x: best.x, y: best.y };
}

/** The blocks moved together so that a frame around `members` covers no other block. The same array when it covers none. */
export function clearedForFrame(members: ReadonlySet<string>, nodes: StudioNode[], chapters: readonly Chapter[]): StudioNode[] {
  const boxes = new Map(nodes.map((node) => [node.id, { ...node.position, ...blockSize(node.data) }]));
  const frame = chapterFrame([...members].flatMap((id) => boxes.get(id) ?? []));
  if (!frame) return nodes;
  const others = nodes.filter((node) => !members.has(node.id)).map((node) => boxes.get(node.id)!);
  const frames = chapters.flatMap((chapter) => chapterFrame(chapter.nodeIds.filter((id) => !members.has(id)).flatMap((id) => boxes.get(id) ?? [])) ?? []);
  const covers = [...others, ...frames].some((box) => frame.x < box.x + box.width && box.x < frame.x + frame.width && frame.y < box.y + box.height && box.y < frame.y + frame.height);
  if (!covers) return nodes;
  const { x, y } = clearOffset([frame], [...others, ...frames]);
  return nodes.map((node) => members.has(node.id) ? { ...node, position: { x: node.position.x + x, y: node.position.y + y } } : node);
}

/** Where copies of blocks go: beside the blocks and chapters that are there, in the same arrangement. */
export function pasteOffset(copies: readonly StudioNode[], nodes: readonly StudioNode[], chapters: readonly Chapter[]): { x: number; y: number } {
  const boxOf = (node: StudioNode): Box => ({ ...node.position, ...blockSize(node.data) });
  const boxes = new Map(nodes.map((node) => [node.id, boxOf(node)]));
  const frames = chapters.flatMap((chapter) => chapterFrame(chapter.nodeIds.flatMap((id) => boxes.get(id) ?? [])) ?? []);
  return clearOffset(copies.map(boxOf), [...boxes.values(), ...frames]);
}

export function portTop(index: number, count: number, height: number): number {
  return (height * (index + 1)) / (count + 1);
}
