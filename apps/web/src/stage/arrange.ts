import type { Point } from './gizmos';
import { unionBounds, type Bounds } from './snapping';

export type Arrangement = 'left' | 'center' | 'right' | 'top' | 'middle' | 'bottom' | 'distribute-x' | 'distribute-y';

/** How far each box has to move to line up with the others, or to leave equal gaps between them. */
export function arrange(how: Arrangement, boxes: ReadonlyArray<{ id: string; bounds: Bounds }>): Map<string, Point> {
  const all = unionBounds(boxes.map((box) => box.bounds));
  const moves = new Map<string, Point>();
  if (!all) return moves;
  if (how === 'distribute-x' || how === 'distribute-y') {
    const [low, high] = how === 'distribute-x' ? [0, 2] : [1, 3];
    const order = [...boxes].sort((a, b) => a.bounds[low] + a.bounds[high] - b.bounds[low] - b.bounds[high] || a.id.localeCompare(b.id));
    if (order.length < 3) return moves;
    // The outer two stay; the ones between them share the room that is left.
    const [first, last] = [order[0].bounds, order[order.length - 1].bounds];
    const inner = order.slice(1, -1).reduce((sum, box) => sum + box.bounds[high] - box.bounds[low], 0);
    const gap = (last[low] - first[high] - inner) / (order.length - 1);
    let at = first[high] + gap;
    for (const box of order.slice(1, -1)) {
      const by = at - box.bounds[low];
      moves.set(box.id, how === 'distribute-x' ? [by, 0] : [0, by]);
      at += box.bounds[high] - box.bounds[low] + gap;
    }
    return moves;
  }
  const [left, bottom, right, top] = all;
  for (const { id, bounds } of boxes) {
    const by: Record<typeof how, Point> = {
      left: [left - bounds[0], 0], right: [right - bounds[2], 0], center: [(left + right - bounds[0] - bounds[2]) / 2, 0],
      bottom: [0, bottom - bounds[1]], top: [0, top - bounds[3]], middle: [0, (bottom + top - bounds[1] - bounds[3]) / 2],
    };
    moves.set(id, by[how]);
  }
  return moves;
}
