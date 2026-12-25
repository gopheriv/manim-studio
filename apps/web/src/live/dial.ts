import type { StudioEdge, StudioNode } from '../types';
import { parseCurve } from './expression';
import { FUNCTION_GRAPH, inputOf, numberOf, SECANT, TRACKER } from './scene';

export const POINT = 'reactive.point_on_graph';
export const TANGENT = 'plot.tangent_at_x';
const AXES = 'geometry.axes';
const CURVES = new Set([FUNCTION_GRAPH, POINT, SECANT, TANGENT]);

/** The small drawing on a block, in a 40 by 40 box: a fixed part, and a part that follows a value. */
export type Dial = { base: string; still: string; live: (value: number) => { line: string; dot: string } };

const f = (value: number) => value.toFixed(1);
const clamp = (value: number, low: number, high: number) => Math.min(high, Math.max(low, value));
const NOTHING = { line: '', dot: '' };

/** The ring on an animation block, filled as the animation runs. */
export function ringPath(progress: number): string {
  if (progress <= 0) return '';
  if (progress >= 1) return RING;
  const angle = progress * Math.PI * 2;
  return `M20 5A15 15 0 ${progress > 0.5 ? 1 : 0} 1 ${f(20 + 15 * Math.sin(angle))} ${f(20 - 15 * Math.cos(angle))}`;
}
export const RING = 'M20 5a15 15 0 1 1 0 30a15 15 0 1 1 0 -30';

export function gauge(low: number, high: number): Dial {
  const angle = (value: number) => ((-120 + 240 * clamp((value - low) / (high - low || 1), 0, 1)) * Math.PI) / 180;
  const at = (radius: number, value: number) => `${f(20 + radius * Math.sin(angle(value)))} ${f(22 - radius * Math.cos(angle(value)))}`;
  let base = '';
  if (high - low < 14) for (let value = Math.ceil(low); value <= high; value++) base += `M${at(16, value)}L${at(13, value)}`;
  return { base: `${base}M${at(16, low)}A16 16 0 1 1 ${at(16, high)}`, still: '', live: (value) => ({ line: `M20 22L${at(12, value)}`, dot: '' }) };
}

/** Axes, or a curve with its moving point, secant or tangent. Null when the block draws no curve of x, or it cannot be read. */
export function curveDial(node: StudioNode, nodes: readonly StudioNode[], edges: readonly StudioEdge[]): Dial | null {
  if (node.data.componentId === AXES) return { base: 'M5 29H35M20 5V35M31 26l4 3l-4 3M17 9l3 -4l3 4', still: '', live: () => NOTHING };
  if (!CURVES.has(node.data.componentId)) return null;
  const curve = parseCurve(node.data.parameters.expression);
  if (!curve) return null;
  const y = (x: number) => curve({ x });
  const axes = nodes.find((item) => item.id === inputOf(edges, node.id, 'axes'));
  const low = numberOf(axes ?? node, 'x_min', -3);
  const high = numberOf(axes ?? node, 'x_max', 3);
  if (!(high > low)) return null;
  const values = Array.from({ length: 25 }, (_, index) => y(low + ((high - low) * index) / 24));
  const finite = values.filter(Number.isFinite);
  if (!finite.length) return null;
  const bottom = Math.min(...finite);
  const top = Math.max(...finite, bottom + 0.001);
  const X = (x: number) => 4 + (32 * (x - low)) / (high - low);
  const Y = (value: number) => 35 - (30 * (value - bottom)) / (top - bottom);
  let pen = false;
  const path = values.map((value, index) => {
    if (!Number.isFinite(value)) { pen = false; return ''; }
    const step = `${pen ? 'L' : 'M'}${f(4 + (32 * index) / 24)} ${f(Y(value))}`;
    pen = true;
    return step;
  }).join('');
  const chord = (from: number, to: number, through: number, slope: number) =>
    [from, to, slope].every(Number.isFinite) && Number.isFinite(y(through))
      ? `M${f(X(from))} ${f(Y(y(through) + slope * (from - through)))}L${f(X(to))} ${f(Y(y(through) + slope * (to - through)))}` : '';
  switch (node.data.componentId) {
    case FUNCTION_GRAPH: return { base: '', still: path, live: () => NOTHING };
    case POINT: return {
      base: path, still: '',
      live: (value) => Number.isFinite(y(value)) ? { line: '', dot: `M${f(X(value) - 3)} ${f(Y(y(value)))}a3 3 0 1 0 6 0a3 3 0 1 0 -6 0Z` } : NOTHING,
    };
    case SECANT: {
      const run = numberOf(node, 'delta', 0.75);
      const reach = (high - low) / 5.5;
      return { base: path, still: '', live: (value) => ({ line: run ? chord(value - reach, value + run + reach, value, (y(value + run) - y(value)) / run) : '', dot: '' }) };
    }
    default: {
      const x = numberOf(node, 'at_x', 0);
      const reach = (high - low) / 4;
      return { base: path, still: chord(x - reach, x + reach, x, (y(x + 1e-4) - y(x - 1e-4)) / 2e-4), live: () => NOTHING };
    }
  }
}

export const drawsCurve = (componentId: string) => CURVES.has(componentId);
export const isTracker = (componentId: string) => componentId === TRACKER;
