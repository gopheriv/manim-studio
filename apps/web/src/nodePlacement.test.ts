import { describe, expect, it } from 'vitest';
import { chooseNodeScreenPosition, type PlacementRect } from './nodePlacement';

const canvas: PlacementRect = { left: 234, top: 122, right: 655, bottom: 423 };
const minimap: PlacementRect = { left: 439, top: 257, right: 640, bottom: 408 };

function boxAt({ x, y }: { x: number; y: number }): PlacementRect {
  return { left: x, top: y, right: x + 172, bottom: y + 54 };
}

function intersects(a: PlacementRect, b: PlacementRect): boolean {
  return a.left < b.right && a.right > b.left && a.top < b.bottom && a.bottom > b.top;
}

describe('click-add node placement', () => {
  it('keeps new nodes inside the visible canvas and clear of the minimap', () => {
    const point = chooseNodeScreenPosition(canvas, [], [minimap]);
    const node = boxAt(point);

    expect(node.left).toBeGreaterThanOrEqual(canvas.left);
    expect(node.top).toBeGreaterThanOrEqual(canvas.top);
    expect(node.right).toBeLessThanOrEqual(canvas.right);
    expect(node.bottom).toBeLessThanOrEqual(canvas.bottom);
    expect(intersects(node, minimap)).toBe(false);
  });

  it('leaves room for a wire between a new block and the ones beside it, at any zoom', () => {
    const wide: PlacementRect = { left: 0, top: 0, right: 420, bottom: 80 };
    const next = chooseNodeScreenPosition(wide, [{ left: 16, top: 16, right: 16 + 172, bottom: 16 + 54 }], []);
    expect(next.x).toBeGreaterThanOrEqual(16 + 172 + 44);
    const small = chooseNodeScreenPosition(wide, [{ left: 16, top: 16, right: 16 + 86, bottom: 16 + 27 }], [], 0.5);
    expect(small.x).toBeGreaterThanOrEqual(16 + 86 + 22);
    expect(small.x).toBeLessThan(16 + 86 + 22 + 12);
  });

  it('finds another visible slot beside an existing node', () => {
    const existing = boxAt({ x: 250, y: 138 });
    const point = chooseNodeScreenPosition(canvas, [existing], [minimap]);
    const node = boxAt(point);

    expect(intersects(node, existing)).toBe(false);
    expect(intersects(node, minimap)).toBe(false);
    expect(node.right).toBeLessThanOrEqual(canvas.right);
  });

  it('moves to a clear lower slot after the first row is occupied', () => {
    const occupied = [
      boxAt({ x: 250, y: 138 }),
      boxAt({ x: 466, y: 138 }),
    ];
    const point = chooseNodeScreenPosition(canvas, occupied, [minimap]);
    const node = boxAt(point);

    expect(intersects(node, minimap)).toBe(false);
    expect(occupied.some((rect) => intersects(node, rect))).toBe(false);
    expect(node.top).toBeGreaterThan(occupied[0].top);
  });

  it('keeps a crowded-canvas fallback away from the minimap', () => {
    const occupied = [
      { left: 250, top: 138, right: 640, bottom: 250 },
      { left: 250, top: 250, right: 439, bottom: 408 },
    ];
    const point = chooseNodeScreenPosition(canvas, occupied, [minimap]);
    const node = boxAt(point);

    expect(intersects(node, minimap)).toBe(false);
    expect(occupied.some((rect) => intersects(node, rect))).toBe(true);
  });

  it('still returns a point inside a very small canvas', () => {
    const tiny: PlacementRect = { left: 12, top: 24, right: 20, bottom: 30 };
    const point = chooseNodeScreenPosition(tiny, [], []);

    expect(point.x).toBeGreaterThanOrEqual(tiny.left);
    expect(point.y).toBeGreaterThanOrEqual(tiny.top);
    expect(point.x).toBeLessThan(tiny.right);
    expect(point.y).toBeLessThan(tiny.bottom);
  });

  it('keeps a new block clear of the tools in the corners', () => {
    const pane = { left: 0, top: 0, right: 460, bottom: 400 };
    const row = [16, 232].map((left) => ({ left, top: 16, right: left + 172, bottom: 70 }));
    const tools = { left: 290, top: 8, right: 452, bottom: 32 };
    const point = chooseNodeScreenPosition(pane, row.slice(0, 1), [tools]);
    expect(point.x < tools.left - 172 || point.y >= tools.bottom).toBe(true);
  });
});
