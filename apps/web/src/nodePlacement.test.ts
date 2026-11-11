import { describe, expect, it } from 'vitest';
import { chooseNodeScreenPosition, type PlacementRect } from './nodePlacement';

const canvas: PlacementRect = { left: 234, top: 122, right: 655, bottom: 423 };
const minimap: PlacementRect = { left: 439, top: 257, right: 640, bottom: 408 };

function boxAt({ x, y }: { x: number; y: number }): PlacementRect {
  return { left: x, top: y, right: x + 150, bottom: y + 110 };
}

function intersects(a: PlacementRect, b: PlacementRect): boolean {
  return a.left < b.right && a.right > b.left && a.top < b.bottom && a.bottom > b.top;
}

describe('click-add node placement', () => {
  it('keeps new nodes inside the visible canvas and clear of the minimap', () => {
    const point = chooseNodeScreenPosition(canvas, [], minimap);
    const node = boxAt(point);

    expect(node.left).toBeGreaterThanOrEqual(canvas.left);
    expect(node.top).toBeGreaterThanOrEqual(canvas.top);
    expect(node.right).toBeLessThanOrEqual(canvas.right);
    expect(node.bottom).toBeLessThanOrEqual(canvas.bottom);
    expect(intersects(node, minimap)).toBe(false);
  });

  it('finds another visible slot beside an existing node', () => {
    const existing = boxAt({ x: 250, y: 138 });
    const point = chooseNodeScreenPosition(canvas, [existing], minimap);
    const node = boxAt(point);

    expect(intersects(node, existing)).toBe(false);
    expect(intersects(node, minimap)).toBe(false);
    expect(node.right).toBeLessThanOrEqual(canvas.right);
  });

  it('moves to a clear lower slot after the first row is occupied', () => {
    const occupied = [
      boxAt({ x: 250, y: 138 }),
      boxAt({ x: 416, y: 138 }),
    ];
    const point = chooseNodeScreenPosition(canvas, occupied, minimap);
    const node = boxAt(point);

    expect(intersects(node, minimap)).toBe(false);
    expect(occupied.some((rect) => intersects(node, rect))).toBe(false);
    expect(node.top).toBeGreaterThan(occupied[0].top);
  });

  it('keeps a crowded-canvas fallback away from the minimap', () => {
    const occupied = [
      boxAt({ x: 250, y: 138 }),
      boxAt({ x: 416, y: 138 }),
      boxAt({ x: 250, y: 264 }),
    ];
    const point = chooseNodeScreenPosition(canvas, occupied, minimap);
    const node = boxAt(point);

    expect(intersects(node, minimap)).toBe(false);
    expect(intersects(node, occupied[0])).toBe(true);
  });

  it('still returns a point inside a very small canvas', () => {
    const tiny: PlacementRect = { left: 12, top: 24, right: 20, bottom: 30 };
    const point = chooseNodeScreenPosition(tiny, [], null);

    expect(point.x).toBeGreaterThanOrEqual(tiny.left);
    expect(point.y).toBeGreaterThanOrEqual(tiny.top);
    expect(point.x).toBeLessThan(tiny.right);
    expect(point.y).toBeLessThan(tiny.bottom);
  });
});
