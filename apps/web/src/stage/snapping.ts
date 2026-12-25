import type { EvaluatedObject } from '../types';
import type { StageScale } from '../live/axes';
import type { Point } from './gizmos';

export type Bounds = readonly [number, number, number, number];
export type Guide = { axis: 'x' | 'y'; at: number };
export type SnapLines = { x: readonly number[]; y: readonly number[] };
export const NO_LINES: SnapLines = { x: [], y: [] };

const MAX_TICKS = 60;

/** What a dragged block can line up with: the middle of the frame, the ticks of the axes, and the edges and middle of the others. */
export function snapLines(objects: readonly EvaluatedObject[], moving: ReadonlySet<string>, scale: StageScale, frame: Point): SnapLines {
  const x = [0];
  const y = [0];
  if (scale.axes) {
    const ticks = (from: number, to: number, at: (value: number) => number) => {
      const [low, high] = [Math.ceil(Math.min(from, to)), Math.floor(Math.max(from, to))];
      return high - low > MAX_TICKS ? [at(0)] : Array.from({ length: high - low + 1 }, (_, index) => at(low + index));
    };
    x.push(...ticks(scale.fromX(-frame[0] / 2), scale.fromX(frame[0] / 2), scale.toX));
    y.push(...ticks(scale.fromY(-frame[1] / 2), scale.fromY(frame[1] / 2), scale.toY));
  }
  for (const object of objects) {
    if (moving.has(object.nodeId) || !object.visible || object.fidelity === 'unavailable') continue;
    const [left, bottom, right, top] = object.bounds;
    x.push(left, (left + right) / 2, right);
    y.push(bottom, (bottom + top) / 2, top);
  }
  return { x, y };
}

function nearest(values: readonly number[], lines: readonly number[], reach: number): { by: number; at: number } | null {
  let best: { by: number; at: number } | null = null;
  for (const at of lines) {
    for (const value of values) {
      const by = at - value;
      if (Math.abs(by) <= reach && (!best || Math.abs(by) < Math.abs(best.by) - 1e-9)) best = { by, at };
    }
  }
  return best;
}

/** The movement corrected so that an edge or the middle of the box meets a line within reach, and those lines. */
export function snapMove(bounds: Bounds, delta: Point, lines: SnapLines, reach: number): { delta: Point; guides: Guide[] } {
  const [left, bottom, right, top] = bounds;
  const x = nearest([left, (left + right) / 2, right].map((value) => value + delta[0]), lines.x, reach);
  const y = nearest([bottom, (bottom + top) / 2, top].map((value) => value + delta[1]), lines.y, reach);
  return {
    delta: [delta[0] + (x?.by ?? 0), delta[1] + (y?.by ?? 0)],
    guides: [...(x ? [{ axis: 'x' as const, at: x.at }] : []), ...(y ? [{ axis: 'y' as const, at: y.at }] : [])],
  };
}

export function unionBounds(all: readonly Bounds[]): Bounds | null {
  if (!all.length) return null;
  return [Math.min(...all.map((box) => box[0])), Math.min(...all.map((box) => box[1])), Math.max(...all.map((box) => box[2])), Math.max(...all.map((box) => box[3]))];
}
