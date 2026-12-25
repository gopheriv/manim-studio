import { describe, expect, it } from 'vitest';
import { blockSize, clearedForFrame, clearOffset, fitViewOptions, minimapSize, portTop } from './canvasLayout';
import type { StudioNode } from './types';

describe('minimapSize', () => {
  it('keeps the minimap in the canvas of a 1280 × 720 window or larger', () => {
    expect(minimapSize(735, 301)).toEqual({ width: 200, height: 150 });
    expect(minimapSize(853, 481)).toEqual({ width: 200, height: 150 });
  });

  it('is smaller beside the stage and hidden where it would cover the graph', () => {
    expect(minimapSize(410, 445)).toEqual({ width: 112, height: 84 });
    expect(minimapSize(900, 230)).toEqual({ width: 112, height: 84 });
    expect(minimapSize(290, 445)).toBeNull();
    expect(minimapSize(900, 210)).toBeNull();
  });
});

describe('fitViewOptions', () => {
  it('reserves room on the left for the minimap only when it is shown, and always for the tools below', () => {
    expect(fitViewOptions({ width: 200, height: 150 }).padding.left).toBe('232px');
    expect(fitViewOptions(null).padding.left).toBe('14px');
    expect(fitViewOptions(null).padding.bottom).toBe('48px');
  });
});

describe('blockSize', () => {
  const port = (id: string) => ({ id, label: id, type: 'mobject' }) as never;
  it('draws animations narrower, and keeps 14 px for each port of a block with many', () => {
    const block = { category: 'Geometry', kind: 'circle', executionBehavior: 'object', inputs: [], outputs: [port('object')] };
    expect(blockSize(block)).toEqual({ width: 172, height: 54 });
    expect(blockSize({ ...block, executionBehavior: 'animation' })).toEqual({ width: 118, height: 54 });
    const many = { ...block, inputs: Array.from({ length: 6 }, (_, index) => port(`in-${index}`)) };
    expect(blockSize(many).height).toBe(96);
    expect(portTop(1, 6, 96) - portTop(0, 6, 96)).toBeGreaterThan(13);
  });
});

describe('clearOffset', () => {
  const box = (x: number, y: number, width = 100, height = 50) => ({ x, y, width, height });

  it('leaves boxes that are already clear where they are', () => {
    expect(clearOffset([box(0, 0)], [box(300, 0)])).toEqual({ x: 0, y: 0 });
    expect(clearOffset([box(0, 0)], [])).toEqual({ x: 0, y: 0 });
  });

  it('puts a copy below its original, and the next one below that', () => {
    expect(clearOffset([box(0, 0)], [box(0, 0)])).toEqual({ x: 0, y: 66 });
    expect(clearOffset([box(0, 0)], [box(0, 0), box(0, 66)])).toEqual({ x: 116, y: 0 });
    expect(clearOffset([box(0, 0)], [box(0, 0), box(0, 66), box(116, 0), box(-116, 0)])).toEqual({ x: 0, y: 132 });
  });

  it('moves a group as one, past everything that any of its boxes would cover', () => {
    const group = [box(0, 0), box(200, 0)];
    const offset = clearOffset(group, [...group, box(200, 60, 100, 90), box(0, -300, 300, 250)]);
    expect(offset).toEqual({ x: 0, y: 166 });
  });
});

describe('room for the frame of a chapter', () => {
  const node = (id: string, x: number, y: number) => ({ id, position: { x, y }, data: { componentId: 'a', category: 'Shapes', kind: 'a', executionBehavior: 'object', inputs: [], outputs: [], parameters: {}, name: id } }) as unknown as StudioNode;

  it('moves the new members together until the frame and its title cover nothing', () => {
    const nodes = [node('a', 0, 0), node('b', 0, 70), node('c', 300, 70), node('far', 0, 900)];
    const moved = clearedForFrame(new Set(['b', 'c']), nodes, []);
    const [a, b, c, far] = moved;
    expect([a, far]).toEqual([nodes[0], nodes[3]]);
    expect(c.position.x - b.position.x).toBe(300);
    expect(b.position.y - 30).toBeGreaterThanOrEqual(blockSize(a.data).height);
    expect(clearedForFrame(new Set(['b', 'c']), moved, [])).toBe(moved);
  });

  it('leaves blocks with enough room where they are', () => {
    const nodes = [node('a', 0, 0), node('b', 0, 300)];
    expect(clearedForFrame(new Set(['b']), nodes, [])).toBe(nodes);
  });
});
