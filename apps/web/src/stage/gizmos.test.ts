import { describe, expect, it } from 'vitest';
import type { EvaluatedObject } from '../types';
import {
  applyAffine,
  buildGizmo,
  clientToScene,
  describePatch,
  dragPatch,
  ghostPaths,
  hitTestObjects,
  invertAffine,
} from './gizmos';

function makeObject(overrides: Partial<EvaluatedObject> = {}): EvaluatedObject {
  return {
    nodeId: 'n1',
    paths: [[[-1, -1], [1, -1], [1, 1], [-1, 1], [-1, -1]]],
    closed: true,
    position: [0, 0],
    transform: [1, 0, 0, 1, 0, 0],
    bounds: [-1, -1, 1, 1],
    color: '#58a6ff',
    fillOpacity: 0.4,
    strokeOpacity: 1,
    visible: true,
    framePlacement: 'inside',
    fidelity: 'exact',
    ...overrides,
  };
}

describe('stage gizmos and hit-testing', () => {
  it('inverts non-singular affine transforms and rejects singular ones', () => {
    const matrix = [2, 0, 0, 3, 1.5, -0.5] as const;
    const inverse = invertAffine(matrix)!;
    const mapped = applyAffine(matrix, [0.5, -1]);
    expect(applyAffine(inverse, mapped)[0]).toBeCloseTo(0.5, 6);
    expect(applyAffine(inverse, mapped)[1]).toBeCloseTo(-1, 6);
    expect(invertAffine([1, 2, 2, 4, 0, 0])).toBeNull();
  });

  it('maps client coordinates to scene coordinates accounting for letterboxing', () => {
    // 16:9 frame inside a taller 400x400 stage: width drives scale (400 / 16 = 25 px/unit), y offset = (400 - 225) / 2 = 87.5
    const rect = { left: 100, top: 50, width: 400, height: 400 };
    const center = clientToScene(300, 250, rect, 16, 9);
    expect(center[0]).toBeCloseTo(0, 6);
    expect(center[1]).toBeCloseTo(0, 6);
    const topRight = clientToScene(500, 50 + 87.5, rect, 16, 9);
    expect(topRight[0]).toBeCloseTo(8, 6);
    expect(topRight[1]).toBeCloseTo(4.5, 6);
  });

  it('prefers outline hits and smaller nested interiors in hitTestObjects', () => {
    const bigBox = makeObject({
      nodeId: 'big',
      paths: [[[-4, -3], [4, -3], [4, 3], [-4, 3], [-4, -3]]],
      bounds: [-4, -3, 4, 3],
    });
    const smallDot = makeObject({
      nodeId: 'dot',
      paths: [[[-0.2, -0.2], [0.2, -0.2], [0.2, 0.2], [-0.2, 0.2], [-0.2, -0.2]]],
      bounds: [-0.2, -0.2, 0.2, 0.2],
    });
    const unavailable = makeObject({
      nodeId: 'broken',
      bounds: [-0.5, -0.5, 0.5, 0.5],
      fidelity: 'unavailable',
    });
    expect(hitTestObjects([bigBox, smallDot, unavailable], [0, 0], 0.05)).toBe('dot');
    expect(hitTestObjects([bigBox, smallDot], [2, 1], 0.05)).toBe('big');
    expect(hitTestObjects([bigBox, smallDot], [4.02, 0], 0.05)).toBe('big');
    expect(hitTestObjects([bigBox, smallDot], [6, 6], 0.05)).toBeNull();
  });

  it('builds gizmos and computes patches for circle, dot, square, rectangle, ellipse, and point_on_graph', () => {
    // Circle under a 2x scale + (1, 0) shift: dragging radius handle to (4, 0) corresponds to local x = 1.5 -> radius 1.5.
    const circleTarget = {
      componentId: 'geometry.circle',
      parameters: { radius: 1 },
      object: makeObject({ position: [1, 0], transform: [2, 0, 0, 2, 1, 0], bounds: [-1, -2, 3, 2] }),
    };
    const circleGizmo = buildGizmo(circleTarget)!;
    expect(circleGizmo.movable).toBe(false);
    expect(circleGizmo.handles.map((h) => h.id)).toEqual(['radius']);
    expect(circleGizmo.handles[0].point).toEqual([3, 0]);
    expect(dragPatch(circleTarget, { handleId: 'radius', start: [3, 0], current: [4, 0] })).toEqual({ radius: 1.5 });

    // Dot supports both move (x, y) and radius.
    const dotTarget = {
      componentId: 'geometry.dot',
      parameters: { x: 1, y: -1, radius: 0.1 },
      object: makeObject({ position: [1, -1], bounds: [0.9, -1.1, 1.1, -0.9] }),
    };
    expect(buildGizmo(dotTarget)?.movable).toBe(true);
    expect(dragPatch(dotTarget, { handleId: 'move', start: [1, -1], current: [2.25, 0.5] })).toEqual({ x: 2.25, y: 0.5 });

    // Square, rectangle, ellipse, point_on_graph.
    const squareTarget = { componentId: 'geometry.square', parameters: { side: 2 }, object: makeObject() };
    expect(dragPatch(squareTarget, { handleId: 'size', start: [1, 1], current: [1.5, 2] })).toEqual({ side: 4 });

    const rectTarget = { componentId: 'geometry.rectangle', parameters: { width: 3, height: 2 }, object: makeObject() };
    expect(dragPatch(rectTarget, { handleId: 'size', start: [1.5, 1], current: [2.25, 1.25] })).toEqual({ width: 4.5, height: 2.5 });

    const ellipseTarget = { componentId: 'geometry.ellipse', parameters: { width: 3, height: 2 }, object: makeObject() };
    expect(dragPatch(ellipseTarget, { handleId: 'size', start: [1.5, 1], current: [2, 0.5] })).toEqual({ width: 4, height: 1 });

    const pogTarget = { componentId: 'reactive.point_on_graph', parameters: { radius: 0.09 }, object: makeObject({ position: [2, 4] }) };
    expect(buildGizmo(pogTarget)?.handles.map((h) => h.id)).toEqual(['radius']);
    expect(dragPatch(pogTarget, { handleId: 'radius', start: [2.09, 4], current: [2.25, 4] })).toEqual({ radius: 0.25 });
  });

  it('builds gizmos and computes patches for line, arrow, vector, polygon, and text', () => {
    const lineTarget = {
      componentId: 'geometry.line',
      parameters: { start: [-2, 0], end: [2, 0] },
      object: makeObject({ closed: false, bounds: [-2, 0, 2, 0] }),
    };
    expect(buildGizmo(lineTarget)?.handles.map((h) => h.id)).toEqual(['move', 'start', 'end']);
    expect(dragPatch(lineTarget, { handleId: 'end', start: [2, 0], current: [3.5, 1.25] })).toEqual({ end: [3.5, 1.25] });
    expect(dragPatch(lineTarget, { handleId: 'move', start: [0, 0], current: [1, 2] })).toEqual({ start: [-1, 2], end: [3, 2] });

    const arrowTarget = {
      componentId: 'geometry.arrow',
      parameters: { start: [-1, 0, 0], end: [1, 0, 0] },
      object: makeObject({ closed: false, bounds: [-1, 0, 1, 0] }),
    };
    expect(dragPatch(arrowTarget, { handleId: 'start', start: [-1, 0], current: [-2, 1] })).toEqual({ start: [-2, 1, 0] });

    const vectorTarget = {
      componentId: 'geometry.vector',
      parameters: { x: 2, y: 1 },
      object: makeObject({ closed: false, position: [1, 0.5], bounds: [0, 0, 2, 1] }),
    };
    expect(buildGizmo(vectorTarget)?.handles.map((h) => h.id)).toEqual(['tip']);
    expect(dragPatch(vectorTarget, { handleId: 'tip', start: [2, 1], current: [-1.5, 2.5] })).toEqual({ x: -1.5, y: 2.5 });

    const polyTarget = {
      componentId: 'geometry.polygon',
      parameters: { vertices: [[-1, -1], [1, -1], [0, 1]] },
      object: makeObject(),
    };
    expect(buildGizmo(polyTarget)?.handles.map((h) => h.id)).toEqual(['move', 'vertex:0', 'vertex:1', 'vertex:2']);
    expect(dragPatch(polyTarget, { handleId: 'vertex:2', start: [0, 1], current: [0.5, 2] })).toEqual({
      vertices: [[-1, -1], [1, -1], [0.5, 2]],
    });

    const textTarget = {
      componentId: 'typography.text',
      parameters: { text: 'Hi', font_size: 36, x: 0, y: 0 },
      object: makeObject({ bounds: [-1, -0.5, 1, 0.5] }),
    };
    expect(buildGizmo(textTarget)?.handles.map((h) => h.id)).toEqual(['move', 'font']);
    expect(dragPatch(textTarget, { handleId: 'font', start: [1, 0.5], current: [2, 1] })).toEqual({ font_size: 72 });
    expect(describePatch({ x: 1.5, y: -0.25 })).toBe('x 1.50 · y -0.25');
    expect(ghostPaths(lineTarget, { handleId: 'end', start: [2, 0], current: [3, 1] })[0]).toEqual([[-2, 0], [3, 1]]);
  });

  it('returns null gizmo for unavailable or unsupported objects', () => {
    expect(buildGizmo({
      componentId: 'geometry.circle',
      parameters: { radius: 1 },
      object: makeObject({ fidelity: 'unavailable' }),
    })).toBeNull();
    expect(buildGizmo({
      componentId: 'physics.pendulum',
      parameters: {},
      object: makeObject(),
    })).toBeNull();
  });
});
