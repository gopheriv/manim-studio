import type { EvaluatedObject } from '../types';

/**
 * Stage manipulation for Fast geometry: hit-testing evaluated objects, the handles shown on a selected primitive, and
 * the parameter patch a handle drag produces. Everything here is pure scene-unit math so it can be unit tested; the
 * preview component only maps pointers to scene units and commits the patch as one undo step.
 *
 * Evaluated objects carry a row-major affine `[a, b, c, d, tx, ty]` from block parameter space to the scene, so drags
 * stay correct when a Shift, Scale or Move block has already transformed the object.
 */

export type Point = readonly [number, number];
export type Affine = readonly [number, number, number, number, number, number];

export type GizmoShape =
  | 'circle' | 'dot' | 'square' | 'rectangle' | 'ellipse' | 'line' | 'arrow' | 'vector' | 'polygon' | 'text' | 'point_on_graph';

/** Blocks with direct stage gizmos, keyed by component id. */
export const GIZMO_SHAPES: Readonly<Record<string, GizmoShape>> = {
  'geometry.circle': 'circle',
  'geometry.dot': 'dot',
  'geometry.square': 'square',
  'geometry.rectangle': 'rectangle',
  'geometry.ellipse': 'ellipse',
  'geometry.line': 'line',
  'geometry.arrow': 'arrow',
  'geometry.vector': 'vector',
  'geometry.polygon': 'polygon',
  'typography.text': 'text',
  'reactive.point_on_graph': 'point_on_graph',
};

export type GizmoHandleKind = 'move' | 'radius' | 'size' | 'endpoint' | 'vertex' | 'font';

export type GizmoHandle = {
  /** Stable id: `move`, `radius`, `size`, `font`, `start`, `end`, `tip` or `vertex:<index>`. */
  id: string;
  kind: GizmoHandleKind;
  point: Point;
  label: string;
};

export type GizmoTarget = {
  componentId: string;
  parameters: Record<string, unknown>;
  object: EvaluatedObject;
};

export type Gizmo = {
  nodeId: string;
  shape: GizmoShape;
  bounds: readonly [number, number, number, number];
  center: Point;
  /** Whether dragging the object body moves it (the block has position parameters). */
  movable: boolean;
  handles: GizmoHandle[];
};

export type GizmoDrag = { handleId: string; start: Point; current: Point };

const MIN_SIZE = 0.01;
const MIN_FONT = 1;
const MAX_FONT = 512;

export function applyAffine(matrix: Affine, [x, y]: Point): [number, number] {
  const [a, b, c, d, tx, ty] = matrix;
  return [a * x + b * y + tx, c * x + d * y + ty];
}

export function invertAffine(matrix: Affine): Affine | null {
  const [a, b, c, d, tx, ty] = matrix;
  const det = a * d - b * c;
  if (!Number.isFinite(det) || Math.abs(det) < 1e-12) return null;
  const ia = d / det;
  const ib = -b / det;
  const ic = -c / det;
  const id = a / det;
  return [ia, ib, ic, id, -(ia * tx + ib * ty), -(ic * tx + id * ty)];
}

function applyLinear(matrix: Affine, [x, y]: Point): [number, number] {
  const [a, b, c, d] = matrix;
  return [a * x + b * y, c * x + d * y];
}

function distance([ax, ay]: Point, [bx, by]: Point): number {
  return Math.hypot(ax - bx, ay - by);
}

/** Rounds to 1/1000 of a scene unit so committed parameters stay readable. */
export function snapValue(value: number): number {
  const rounded = Math.round(value * 1000) / 1000;
  return Object.is(rounded, -0) ? 0 : rounded;
}

function numberParam(parameters: Record<string, unknown>, name: string, fallback: number): number {
  const value = parameters[name];
  return typeof value === 'number' && Number.isFinite(value) ? value : fallback;
}

function pointParam(parameters: Record<string, unknown>, name: string, fallback: Point): Point {
  const value = parameters[name];
  if (Array.isArray(value) && typeof value[0] === 'number' && typeof value[1] === 'number') return [value[0], value[1]];
  return fallback;
}

/** Replaces the x/y components of a vector parameter, keeping any further components (a z of 0, say). */
function withXY(original: unknown, [x, y]: Point): number[] {
  const rest = Array.isArray(original) ? original.slice(2) : [];
  return [snapValue(x), snapValue(y), ...rest.map((item) => (typeof item === 'number' ? item : 0))];
}

function verticesParam(parameters: Record<string, unknown>): Point[] {
  const value = parameters.vertices;
  if (!Array.isArray(value)) return [];
  return value.filter((item): item is number[] => (
    Array.isArray(item) && typeof item[0] === 'number' && typeof item[1] === 'number'
  )).map((item) => [item[0], item[1]] as const);
}

function hasXY(parameters: Record<string, unknown>): boolean {
  return typeof parameters.x === 'number' && typeof parameters.y === 'number';
}

export function gizmoShape(componentId: string): GizmoShape | null {
  return GIZMO_SHAPES[componentId] ?? null;
}

function isMovable(shape: GizmoShape, parameters: Record<string, unknown>): boolean {
  if (shape === 'line' || shape === 'arrow') return true;
  if (shape === 'polygon') return verticesParam(parameters).length > 0;
  return hasXY(parameters) && shape !== 'vector';
}

/** Handles for a selected object, or null when the block has no gizmo or its transform cannot be inverted. */
export function buildGizmo({ componentId, parameters, object }: GizmoTarget): Gizmo | null {
  const shape = gizmoShape(componentId);
  if (!shape || !object.visible || object.fidelity === 'unavailable') return null;
  const matrix = object.transform;
  const inverse = invertAffine(matrix);
  if (!inverse) return null;
  const center: Point = object.position;
  const localCenter = applyAffine(inverse, center);
  const at = (dx: number, dy: number) => applyAffine(matrix, [localCenter[0] + dx, localCenter[1] + dy]);
  const handles: GizmoHandle[] = [];
  const movable = isMovable(shape, parameters);
  if (movable) handles.push({ id: 'move', kind: 'move', point: center, label: 'Move' });

  switch (shape) {
    case 'circle':
    case 'dot':
    case 'point_on_graph': {
      const radius = numberParam(parameters, 'radius', shape === 'circle' ? 1 : 0.08);
      handles.push({ id: 'radius', kind: 'radius', point: at(radius, 0), label: 'Radius' });
      break;
    }
    case 'square': {
      const half = numberParam(parameters, 'side', 2) / 2;
      handles.push({ id: 'size', kind: 'size', point: at(half, half), label: 'Side length' });
      break;
    }
    case 'rectangle':
    case 'ellipse': {
      const halfWidth = numberParam(parameters, 'width', 3) / 2;
      const halfHeight = numberParam(parameters, 'height', 2) / 2;
      handles.push({ id: 'size', kind: 'size', point: at(halfWidth, halfHeight), label: 'Width and height' });
      break;
    }
    case 'line':
    case 'arrow':
      handles.push(
        { id: 'start', kind: 'endpoint', point: applyAffine(matrix, pointParam(parameters, 'start', [-2, 0])), label: 'Start' },
        { id: 'end', kind: 'endpoint', point: applyAffine(matrix, pointParam(parameters, 'end', [2, 0])), label: 'End' },
      );
      break;
    case 'vector':
      handles.push({
        id: 'tip',
        kind: 'endpoint',
        point: applyAffine(matrix, [numberParam(parameters, 'x', 2), numberParam(parameters, 'y', 1)]),
        label: 'Tip',
      });
      break;
    case 'polygon':
      verticesParam(parameters).forEach((vertex, index) => {
        handles.push({ id: `vertex:${index}`, kind: 'vertex', point: applyAffine(matrix, vertex), label: `Vertex ${index + 1}` });
      });
      break;
    case 'text':
      handles.push({ id: 'font', kind: 'font', point: [object.bounds[2], object.bounds[3]], label: 'Font size' });
      break;
  }
  return { nodeId: object.nodeId, shape, bounds: object.bounds, center, movable, handles };
}

/**
 * The parameter patch for dragging `handleId` from `start` to `current` (scene units), relative to the parameters the
 * drag began with. Returns null for an unknown handle or a singular transform.
 */
export function dragPatch(
  { componentId, parameters, object }: GizmoTarget,
  { handleId, start, current }: GizmoDrag,
): Record<string, unknown> | null {
  const shape = gizmoShape(componentId);
  const inverse = invertAffine(object.transform);
  if (!shape || !inverse) return null;
  const localCenter = applyAffine(inverse, object.position);
  const local = applyAffine(inverse, current);

  if (handleId === 'move') {
    if (!isMovable(shape, parameters)) return null;
    const [dx, dy] = applyLinear(inverse, [current[0] - start[0], current[1] - start[1]]);
    if (shape === 'line' || shape === 'arrow') {
      const from = pointParam(parameters, 'start', [-2, 0]);
      const to = pointParam(parameters, 'end', [2, 0]);
      return {
        start: withXY(parameters.start, [from[0] + dx, from[1] + dy]),
        end: withXY(parameters.end, [to[0] + dx, to[1] + dy]),
      };
    }
    if (shape === 'polygon') {
      const original = Array.isArray(parameters.vertices) ? parameters.vertices : [];
      return {
        vertices: verticesParam(parameters).map(([x, y], index) => withXY(original[index], [x + dx, y + dy])),
      };
    }
    return {
      x: snapValue(numberParam(parameters, 'x', 0) + dx),
      y: snapValue(numberParam(parameters, 'y', 0) + dy),
    };
  }

  if (handleId === 'radius' && (shape === 'circle' || shape === 'dot' || shape === 'point_on_graph')) {
    return { radius: snapValue(Math.max(MIN_SIZE, distance(local, localCenter))) };
  }
  if (handleId === 'size' && shape === 'square') {
    const half = Math.max(Math.abs(local[0] - localCenter[0]), Math.abs(local[1] - localCenter[1]));
    return { side: snapValue(Math.max(MIN_SIZE, 2 * half)) };
  }
  if (handleId === 'size' && (shape === 'rectangle' || shape === 'ellipse')) {
    return {
      width: snapValue(Math.max(MIN_SIZE, 2 * Math.abs(local[0] - localCenter[0]))),
      height: snapValue(Math.max(MIN_SIZE, 2 * Math.abs(local[1] - localCenter[1]))),
    };
  }
  if ((handleId === 'start' || handleId === 'end') && (shape === 'line' || shape === 'arrow')) {
    return { [handleId]: withXY(parameters[handleId], local) };
  }
  if (handleId === 'tip' && shape === 'vector') {
    return { x: snapValue(local[0]), y: snapValue(local[1]) };
  }
  if (handleId.startsWith('vertex:') && shape === 'polygon') {
    const index = Number(handleId.slice('vertex:'.length));
    const original = Array.isArray(parameters.vertices) ? parameters.vertices : [];
    const vertices = verticesParam(parameters);
    if (!Number.isInteger(index) || index < 0 || index >= vertices.length) return null;
    return {
      vertices: vertices.map((vertex, position) => (
        position === index ? withXY(original[position], local) : withXY(original[position], vertex)
      )),
    };
  }
  if (handleId === 'font' && shape === 'text') {
    const from = distance(start, object.position);
    if (from < 1e-9) return null;
    const size = numberParam(parameters, 'font_size', 36) * distance(current, object.position) / from;
    return { font_size: Math.min(MAX_FONT, Math.max(MIN_FONT, Math.round(size))) };
  }
  return null;
}

function circlePath([cx, cy]: Point, rx: number, ry: number, segments = 48): Point[] {
  return Array.from({ length: segments + 1 }, (_, index) => {
    const angle = (index / segments) * Math.PI * 2;
    return [cx + rx * Math.cos(angle), cy + ry * Math.sin(angle)] as const;
  });
}

function boxPath([cx, cy]: Point, halfWidth: number, halfHeight: number): Point[] {
  return [
    [cx - halfWidth, cy - halfHeight], [cx + halfWidth, cy - halfHeight],
    [cx + halfWidth, cy + halfHeight], [cx - halfWidth, cy + halfHeight], [cx - halfWidth, cy - halfHeight],
  ];
}

/**
 * Scene-space outline of the object as the drag would leave it, drawn as a ghost at pointer rate while the server
 * evaluation is only requested after the drag commits.
 */
export function ghostPaths(target: GizmoTarget, drag: GizmoDrag): Point[][] {
  const { componentId, parameters, object } = target;
  const shape = gizmoShape(componentId);
  const inverse = invertAffine(object.transform);
  const patch = dragPatch(target, drag);
  if (!shape || !inverse || !patch) return [];
  const next = { ...parameters, ...patch };
  const matrix = object.transform;
  const toScene = (path: Point[]) => path.map((point) => applyAffine(matrix, point));
  let localCenter: Point = applyAffine(inverse, object.position);
  if (drag.handleId === 'move' && hasXY(parameters)) {
    const [dx, dy] = applyLinear(inverse, [drag.current[0] - drag.start[0], drag.current[1] - drag.start[1]]);
    localCenter = [localCenter[0] + dx, localCenter[1] + dy];
  }

  switch (shape) {
    case 'circle':
    case 'dot':
    case 'point_on_graph': {
      const radius = numberParam(next, 'radius', 1);
      return [toScene(circlePath(localCenter, radius, radius))];
    }
    case 'square': {
      const half = numberParam(next, 'side', 2) / 2;
      return [toScene(boxPath(localCenter, half, half))];
    }
    case 'rectangle':
      return [toScene(boxPath(localCenter, numberParam(next, 'width', 3) / 2, numberParam(next, 'height', 2) / 2))];
    case 'ellipse':
      return [toScene(circlePath(localCenter, numberParam(next, 'width', 3) / 2, numberParam(next, 'height', 2) / 2))];
    case 'line':
    case 'arrow':
      return [toScene([pointParam(next, 'start', [-2, 0]), pointParam(next, 'end', [2, 0])])];
    case 'vector':
      return [toScene([[0, 0], [numberParam(next, 'x', 2), numberParam(next, 'y', 1)]])];
    case 'polygon': {
      const vertices = verticesParam(next);
      return vertices.length ? [toScene([...vertices, vertices[0]])] : [];
    }
    case 'text': {
      const [left, bottom, right, top] = object.bounds;
      const scale = numberParam(next, 'font_size', 36) / Math.max(MIN_FONT, numberParam(parameters, 'font_size', 36));
      const [dx, dy] = drag.handleId === 'move' ? [drag.current[0] - drag.start[0], drag.current[1] - drag.start[1]] : [0, 0];
      const [cx, cy] = [(left + right) / 2 + dx, (bottom + top) / 2 + dy];
      return [boxPath([cx, cy], ((right - left) / 2) * scale, ((top - bottom) / 2) * scale)];
    }
  }
}

function formatNumber(value: unknown): string {
  return typeof value === 'number' ? value.toFixed(2) : '–';
}

function formatPoint(value: unknown): string {
  return Array.isArray(value) ? `(${formatNumber(value[0])}, ${formatNumber(value[1])})` : '–';
}

/** Live readout for a drag patch, e.g. `x 1.25 · y -0.50` or `r 1.40`. */
export function describePatch(patch: Record<string, unknown> | null, handleId?: string): string {
  if (!patch) return '';
  const parts: string[] = [];
  if ('x' in patch || 'y' in patch) parts.push(`x ${formatNumber(patch.x)} · y ${formatNumber(patch.y)}`);
  if ('radius' in patch) parts.push(`r ${formatNumber(patch.radius)}`);
  if ('side' in patch) parts.push(`side ${formatNumber(patch.side)}`);
  if ('width' in patch || 'height' in patch) parts.push(`w ${formatNumber(patch.width)} · h ${formatNumber(patch.height)}`);
  if ('start' in patch) parts.push(`start ${formatPoint(patch.start)}`);
  if ('end' in patch) parts.push(`end ${formatPoint(patch.end)}`);
  if ('vertices' in patch && Array.isArray(patch.vertices)) {
    const index = handleId?.startsWith('vertex:') ? Number(handleId.slice('vertex:'.length)) : null;
    parts.push(index !== null && Number.isInteger(index)
      ? `vertex ${index + 1} ${formatPoint(patch.vertices[index])}`
      : `${patch.vertices.length} vertices moved`);
  }
  if ('font_size' in patch) parts.push(`font ${String(patch.font_size)}`);
  return parts.join(' · ');
}

function pointInPolygon([x, y]: Point, path: ReadonlyArray<Point>): boolean {
  let inside = false;
  for (let index = 0, previous = path.length - 1; index < path.length; previous = index, index += 1) {
    const [xi, yi] = path[index];
    const [xj, yj] = path[previous];
    if ((yi > y) !== (yj > y) && x < ((xj - xi) * (y - yi)) / (yj - yi) + xi) inside = !inside;
  }
  return inside;
}

export function distanceToSegment(point: Point, from: Point, to: Point): number {
  const [px, py] = point;
  const [ax, ay] = from;
  const [bx, by] = to;
  const dx = bx - ax;
  const dy = by - ay;
  const lengthSquared = dx * dx + dy * dy;
  if (lengthSquared === 0) return Math.hypot(px - ax, py - ay);
  const t = Math.max(0, Math.min(1, ((px - ax) * dx + (py - ay) * dy) / lengthSquared));
  return Math.hypot(px - (ax + t * dx), py - (ay + t * dy));
}

/**
 * The node under a scene-space point. An outline within `tolerance` wins over a filled interior, and among interiors
 * the smallest object wins, so a dot on top of axes or a large rectangle stays selectable.
 */
export function hitTestObjects(objects: ReadonlyArray<EvaluatedObject>, point: Point, tolerance: number): string | null {
  let interior: { nodeId: string; area: number } | null = null;
  for (let index = objects.length - 1; index >= 0; index -= 1) {
    const object = objects[index];
    if (!object.visible || object.fidelity === 'unavailable') continue;
    const [left, bottom, right, top] = object.bounds;
    if (point[0] < left - tolerance || point[0] > right + tolerance || point[1] < bottom - tolerance || point[1] > top + tolerance) {
      continue;
    }
    for (const path of object.paths) {
      for (let segment = 1; segment < path.length; segment += 1) {
        if (distanceToSegment(point, path[segment - 1], path[segment]) <= tolerance) return object.nodeId;
      }
      if (path.length === 1 && distance(point, path[0]) <= tolerance) return object.nodeId;
    }
    if (object.closed && object.paths.some((path) => path.length > 2 && pointInPolygon(point, path))) {
      const area = Math.max(0, right - left) * Math.max(0, top - bottom);
      if (!interior || area < interior.area) interior = { nodeId: object.nodeId, area };
    }
  }
  return interior?.nodeId ?? null;
}

export type StageRect = { left: number; top: number; width: number; height: number };

/**
 * Scene units per client pixel and the letterbox offset of a frame drawn with `object-fit: contain` (the canvas) or
 * `preserveAspectRatio="xMidYMid meet"` (the SVG overlay) inside `rect`.
 */
export function stageViewport(rect: StageRect, frameWidth: number, frameHeight: number) {
  const scale = Math.min(rect.width / frameWidth, rect.height / frameHeight);
  return {
    pixelsPerUnit: scale,
    offsetX: rect.left + (rect.width - frameWidth * scale) / 2,
    offsetY: rect.top + (rect.height - frameHeight * scale) / 2,
  };
}

/** Maps a pointer position to scene units (origin at the frame centre, y up). */
export function clientToScene(
  clientX: number,
  clientY: number,
  rect: StageRect,
  frameWidth: number,
  frameHeight: number,
): [number, number] {
  const { pixelsPerUnit, offsetX, offsetY } = stageViewport(rect, frameWidth, frameHeight);
  if (!(pixelsPerUnit > 0)) return [0, 0];
  return [(clientX - offsetX) / pixelsPerUnit - frameWidth / 2, frameHeight / 2 - (clientY - offsetY) / pixelsPerUnit];
}
