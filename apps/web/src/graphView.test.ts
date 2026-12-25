import { describe, expect, it } from 'vitest';
import { alignFrames, chapterNodeId, dropTargets, edgeView, FOLDED_HEIGHT, graphView, stack } from './graphView';
import type { Chapter, StudioEdge, StudioNode } from './types';

const node = (id: string, x: number, y: number): StudioNode => ({
  id, type: 'studio', position: { x, y },
  data: { componentId: 'geometry.circle', name: id, category: 'Geometry', description: '', kind: 'circle', executionBehavior: 'object', parameters: {}, inputs: [], outputs: [] },
});
const chapter = (id: string, ...nodeIds: string[]): Chapter => ({ id, name: id, color: '#7ea6cf', nodeIds });
const NONE = new Set<string>();
const nodes = [node('a', 0, 0), node('b', 0, 100), node('c', 0, 300), node('loose', 0, 500)];
const chapters = [chapter('one', 'a', 'b'), chapter('two', 'c')];
const at = (view: ReturnType<typeof graphView>, id: string) => view.nodes.find((item) => item.id === id)!;

describe('the graph with chapters', () => {
  it('returns the same blocks when there are no chapters', () => {
    expect(graphView(nodes, [], [], NONE, NONE).nodes).toBe(nodes);
  });

  it('frames each chapter behind its blocks and leaves the blocks alone', () => {
    const view = graphView(nodes, chapters, [], NONE, NONE);
    expect(view.nodes.slice(2)).toEqual(nodes);
    expect(at(view, chapterNodeId('one'))).toMatchObject({ position: { x: -12, y: -30 }, width: 196, height: 196, zIndex: -1 });
  });

  it('hides the blocks of a folded chapter and moves up what is below it', () => {
    const view = graphView(nodes, chapters, [], new Set(['one']), NONE);
    const freed = 196 - FOLDED_HEIGHT;
    expect(at(view, 'a').hidden).toBe(true);
    expect(at(view, chapterNodeId('one')).height).toBe(FOLDED_HEIGHT);
    expect(at(view, 'c').position.y).toBe(300 - freed);
    expect(at(view, 'loose').position.y).toBe(500 - freed);
    expect(view.lift.get('c')).toBe(freed);
  });

  it('does not stretch a frame after a block that is dragged out of it', () => {
    const away = nodes.map((item) => item.id === 'b' ? node('b', 900, 900) : item);
    const view = graphView(away, chapters, [], NONE, new Set(['b']));
    expect(at(view, chapterNodeId('one'))).toMatchObject({ width: 196, height: 96 });
  });

  it('keeps the room between chapters when several are folded', () => {
    const row = (y: number) => ({ box: { x: 0, y, width: 100, height: 100 }, height: 46 });
    expect(stack([row(0), row(120), row(240)])).toEqual([0, 66, 132]);
  });

  it('gives chapters in one column the same left and right edges', () => {
    const box = (x: number, y: number, width: number) => ({ x, y, width, height: 100 });
    expect(alignFrames([box(0, 0, 400), box(100, 150, 200)], [])).toEqual([box(0, 0, 400), box(0, 150, 400)]);
    // Side by side, or with another block in the way, they keep their own width.
    const beside = [box(0, 0, 100), box(200, 50, 100)];
    expect(alignFrames(beside, [])).toBe(beside);
    const stacked = [box(0, 0, 400), box(100, 150, 200)];
    expect(alignFrames(stacked, [box(320, 160, 60)])).toBe(stacked);
  });

  it('keeps boxes apart that sit beside each other', () => {
    const tall = { box: { x: 200, y: 0, width: 100, height: 400 }, height: 400 };
    const folded = { box: { x: 0, y: 0, width: 100, height: 200 }, height: 46 };
    const wide = { box: { x: 0, y: 420, width: 300, height: 50 }, height: 50 };
    expect(stack([tall, folded, wide])).toEqual([0, 0, 420]);
  });
});

describe('wires with folded chapters', () => {
  const edge = (id: string, source: string, target: string): StudioEdge => ({ id, source, target, sourceHandle: 'object', targetHandle: 'object' });
  it('drops wires inside a folded chapter and joins the others to its frame once', () => {
    const drawn = edgeView([edge('in', 'a', 'b'), edge('x', 'a', 'c'), edge('y', 'b', 'c')], chapters, new Set(['one']));
    expect(drawn.map((item) => [item.id, item.source, item.sourceHandle, item.target])).toEqual([['x', chapterNodeId('one'), 'out', 'c']]);
  });
});

describe('dropping blocks', () => {
  const move = (id: string, x: number, y: number) => nodes.map((item) => item.id === id ? node(id, x, y) : item);
  it('joins the chapter it is dropped in', () => {
    expect(dropTargets(move('loose', 10, 40), chapters, new Set(['loose']), NONE)).toEqual([{ nodeId: 'loose', chapterId: 'one' }]);
  });
  it('leaves its chapter when dropped well outside', () => {
    expect(dropTargets(move('b', 900, 900), chapters, new Set(['b']), NONE)).toEqual([{ nodeId: 'b', chapterId: null }]);
  });
  it('stays when moved within its chapter, or when the whole chapter is dragged', () => {
    expect(dropTargets(move('b', 20, 60), chapters, new Set(['b']), NONE)).toEqual([]);
    expect(dropTargets(move('c', 900, 900), chapters, new Set(['c']), NONE)).toEqual([]);
  });
});
