import type { EvaluatedObject, StudioNode } from '../types';

/** Turns scene units into the units of the scene's axes, and back. */
export type StageScale = {
  toX: (value: number) => number;
  toY: (value: number) => number;
  fromX: (scene: number) => number;
  fromY: (scene: number) => number;
  /** False when the numbers are plain scene units. */
  axes: boolean;
};

export const SCENE_SCALE: StageScale = { toX: (v) => v, toY: (v) => v, fromX: (v) => v, fromY: (v) => v, axes: false };

const AXES = new Set(['geometry.axes', 'geometry.number_plane']);

export function isAxes(componentId: string): boolean {
  return AXES.has(componentId);
}

/** Null when the axes are rotated, sheared or not measurable, where rulers along the frame would lie. */
export function axesScale(node: StudioNode | undefined, object?: EvaluatedObject): StageScale | null {
  if (!node || !isAxes(node.data.componentId)) return null;
  const read = (name: string) => Number(node.data.parameters[name]);
  const [xMin, xMax, yMin, yMax, width, height] = ['x_min', 'x_max', 'y_min', 'y_max', 'x_length', 'y_length'].map(read);
  if (![xMin, xMax, yMin, yMax, width, height].every(Number.isFinite) || xMax <= xMin || yMax <= yMin || width <= 0 || height <= 0) return null;
  const [a, b, c, d, tx, ty] = object?.transform ?? [1, 0, 0, 1, 0, 0];
  if (Math.abs(b) > 1e-6 || Math.abs(c) > 1e-6 || Math.abs(a) < 1e-6 || Math.abs(d) < 1e-6) return null;
  const sx = (width / (xMax - xMin)) * a;
  const sy = (height / (yMax - yMin)) * d;
  const cx = (xMin + xMax) / 2;
  const cy = (yMin + yMax) / 2;
  return {
    toX: (value) => (value - cx) * sx + tx, toY: (value) => (value - cy) * sy + ty,
    fromX: (scene) => (scene - tx) / sx + cx, fromY: (scene) => (scene - ty) / sy + cy, axes: true,
  };
}

export type RulerMark = { at: number; label: string | null };

/**
 * Ruler ticks between two values, with positions from 0 to 1. Labels are at least `room` pixels apart, and there
 * are four short ticks between two labelled ones.
 */
export function rulerMarks(from: number, to: number, pixels: number, room = 24): RulerMark[] {
  const span = Math.abs(to - from);
  if (!(span > 0) || !(pixels > 0) || !Number.isFinite(span)) return [];
  const perUnit = pixels / span;
  const base = 10 ** Math.floor(Math.log10(room / perUnit));
  const fitting = [1, 2, 5, 10].map((n) => n * base).find((n) => n * perUnit >= room) ?? base * 10;
  // Whole numbers read better than halves while there are enough of them.
  const step = span >= 4 ? Math.max(1, fitting) : fitting;
  const small = step / 5;
  const digits = Math.max(0, -Math.floor(Math.log10(step) + 1e-9));
  const low = Math.min(from, to);
  const marks: RulerMark[] = [];
  for (let index = Math.ceil(low / small - 1e-9); index * small <= Math.max(from, to) + 1e-9; index++) {
    const value = index * small;
    const at = (value - from) / (to - from);
    const main = index % 5 === 0;
    const label = Math.abs(value) < small / 2 ? '0' : value.toFixed(digits).replace('-', '−');
    marks.push({ at, label: main && at > 0.02 && at < 0.98 ? label : null });
  }
  return marks;
}
