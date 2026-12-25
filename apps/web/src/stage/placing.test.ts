import { describe, expect, it } from 'vitest';
import { SCENE_SCALE } from '../live/axes';
import { cleanPlacement } from '../placement';
import type { EvaluatedObject, Placement2D } from '../types';
import { arrange } from './arrange';
import { buildGizmo, describeChange, dragChange, ghostPaths, type GizmoTarget } from './gizmos';
import { snapLines, snapMove } from './snapping';

const box = (left: number, bottom: number, right: number, top: number, more: Partial<EvaluatedObject> = {}): EvaluatedObject => ({
  nodeId: 'it', paths: [[[left, bottom], [right, bottom], [right, top], [left, top]]], closed: true, bounds: [left, bottom, right, top],
  position: [(left + right) / 2, (bottom + top) / 2], transform: [1, 0, 0, 1, 0, 0], color: '#ffffff', fillOpacity: 0, strokeOpacity: 1,
  visible: true, framePlacement: 'inside', fidelity: 'exact', pivot: [(left + right) / 2, (bottom + top) / 2], pivotNow: [(left + right) / 2, (bottom + top) / 2], ...more });
const target = (object: EvaluatedObject, placement?: Placement2D, componentId = 'geometry.star', parameters: Record<string, unknown> = {}): GizmoTarget =>
  ({ componentId, parameters, placement, object });

describe('placing a block on the stage', () => {
  it('gives every free block handles, and none to one that belongs to another', () => {
    expect(buildGizmo(target(box(-1, -1, 1, 1)))?.handles.map(({ id }) => id)).toEqual(['move', 'scale', 'rotate']);
    expect(buildGizmo(target(box(-1, -1, 1, 1, { pivot: undefined, pivotNow: undefined })))).toBeNull();
    // A circle has its radius, and looks the same when turned.
    expect(buildGizmo(target(box(-1, -1, 1, 1), undefined, 'geometry.circle', { radius: 1 }))?.handles.map(({ id }) => id)).toEqual(['move', 'radius']);
  });

  it('moves the pivot by what the animations leave of the drag', () => {
    const drag = { handleId: 'move', start: [0, 0], current: [1, 0.5] } as const;
    expect(dragChange(target(box(-1, -1, 1, 1)), drag)).toEqual({ placement: { position: [1, 0.5] } });
    // The block was turned by 90° and doubled by the author, then doubled again by an animation.
    const placed = target(box(-1, -1, 1, 1, { transform: [0, -4, 4, 0, 0, 0] }), { rotation: 90, scale: 2 });
    expect(dragChange(placed, drag)).toEqual({ placement: { rotation: 90, scale: 2, position: [0.5, 0.25] } });
  });

  it('moves a text by its own numbers until a placement decides where it is', () => {
    const drag = { handleId: 'move', start: [0, 0], current: [1, 0] } as const;
    const text = { x: 2, y: 1, font_size: 36 };
    expect(dragChange(target(box(1, 0, 3, 2), undefined, 'typography.text', text), drag)).toEqual({ parameters: { x: 3, y: 1 } });
    const turned = target(box(1, 0, 3, 2, { transform: [0, -1, 1, 0, 0, 0] }), { rotation: 90 }, 'typography.text', text);
    expect(dragChange(turned, drag)).toEqual({ parameters: { x: 3, y: 1 } });
    expect(dragChange(target(box(1, 0, 3, 2), { position: [2, 1] }, 'typography.text', text), drag)).toEqual({ placement: { position: [3, 1] } });
  });

  it('turns in steps of 15 degrees unless Alt is held, and scales around the pivot', () => {
    const at = (degrees: number) => [2 * Math.cos((degrees * Math.PI) / 180), 2 * Math.sin((degrees * Math.PI) / 180)] as const;
    const turn = (to: number, free = false, placement?: Placement2D) => dragChange(target(box(-1, -1, 1, 1), placement), { handleId: 'rotate', start: at(90), current: at(90 + to), free });
    expect(turn(43)?.placement?.rotation).toBe(45);
    expect(turn(43, true)?.placement?.rotation).toBe(43);
    expect(turn(-100, false, { rotation: -100 })?.placement?.rotation).toBe(160);
    const scaled = target(box(-1, -1, 1, 1), { scale: 1.5 });
    const grow = { handleId: 'scale', start: [1, 1], current: [2, 2] } as const;
    expect(dragChange(scaled, grow)).toEqual({ placement: { scale: 3 } });
    expect(ghostPaths(scaled, grow)[0][2]).toEqual([2, 2]);
    expect(describeChange(dragChange(scaled, grow), 'scale')).toBe('× 3.00');
  });

  it('leaves nothing in the document for a placement that changes nothing', () => {
    expect(cleanPlacement({ position: null, rotation: 0, scale: 1, pivot: 'left' })).toBeUndefined();
    expect(cleanPlacement({ position: [0, 0], rotation: 0, scale: 1, pivot: 'left' })).toEqual({ position: [0, 0], pivot: 'left' });
  });
});

describe('lining blocks up', () => {
  it('snaps edges and middles to the frame, the axes and other blocks, never to the moving ones', () => {
    const others = [box(3, 1, 5, 2, { nodeId: 'other' }), box(9, 9, 10, 10, { nodeId: 'hidden', visible: false }), box(-1, -1, 1, 1)];
    const lines = snapLines(others, new Set(['it']), SCENE_SCALE, [14, 8]);
    expect(lines.x).toEqual([0, 3, 4, 5]);
    const snapped = snapMove([-1, -1, 1, 1], [1.95, 0.4], lines, 0.1);
    expect(snapped.delta[0]).toBeCloseTo(2);
    expect(snapped).toMatchObject({ delta: [expect.any(Number), 0.4], guides: [{ axis: 'x', at: 3 }] });
    expect(snapMove([-1, -1, 1, 1], [0.5, 0.3], lines, 0.1)).toEqual({ delta: [0.5, 0.3], guides: [] });
    const scale = { ...SCENE_SCALE, toX: (v: number) => v * 2, fromX: (v: number) => v / 2, axes: true };
    expect(snapLines([], new Set(), scale, [8, 8]).x).toEqual([0, -4, -2, 0, 2, 4]);
  });

  it('aligns edges and leaves equal gaps', () => {
    const boxes = [{ id: 'a', bounds: [0, 0, 1, 1] }, { id: 'b', bounds: [2, 3, 4, 4] }, { id: 'c', bounds: [9, 1, 10, 3] }] as const;
    expect(Object.fromEntries(arrange('left', boxes))).toEqual({ a: [0, 0], b: [-2, 0], c: [-9, 0] });
    expect(Object.fromEntries(arrange('top', boxes))).toEqual({ a: [0, 3], b: [0, 0], c: [0, 1] });
    expect(Object.fromEntries(arrange('middle', boxes))).toEqual({ a: [0, 1.5], b: [0, -1.5], c: [0, 0] });
    // 10 wide with 4 of blocks: two gaps of 3.
    expect(Object.fromEntries(arrange('distribute-x', boxes))).toEqual({ b: [2, 0] });
    expect(arrange('distribute-y', boxes.slice(0, 2)).size).toBe(0);
  });
});
