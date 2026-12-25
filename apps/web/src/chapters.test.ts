import { describe, expect, it } from 'vitest';
import { CHAPTER_COLORS, chapterFrame, chapterRibbon, chapterTime, createChapter, moveToChapter, pruneChapters } from './chapters';
import type { Chapter, TimelineEvent } from './types';

const chapter = (id: string, nodeIds: string[], color = '#7ea6cf'): Chapter => ({ id, name: id, color, nodeIds });
const event = (nodeId: string, start: number, duration: number): TimelineEvent => ({ id: `e-${nodeId}`, nodeId, start, duration });

describe('chapters', () => {
  it('keeps a block in one chapter only, and drops a chapter that loses its last block', () => {
    const first = createChapter([], ['a', 'b'], 'one', 'The curve');
    const second = createChapter(first, ['b'], 'two');
    expect(second.map((item) => [item.name, item.nodeIds])).toEqual([['The curve', ['a']], ['Chapter 2', ['b']]]);
    expect(second[1].color).toBe(CHAPTER_COLORS[1]);
    expect(moveToChapter(second, ['b'], 'one').map((item) => item.nodeIds)).toEqual([['a', 'b']]);
    expect(moveToChapter(second, ['a'], 'one')).toBe(second);
    expect(createChapter(second, [], 'three')).toBe(second);
  });

  it('forgets removed and repeated blocks without touching an intact list', () => {
    const chapters = [chapter('one', ['a', 'b']), chapter('two', ['b', 'c'])];
    expect(pruneChapters(chapters, new Set(['b'])).map((item) => item.nodeIds)).toEqual([['b']]);
    const intact = [chapter('one', ['a'])];
    expect(pruneChapters(intact, new Set(['a', 'z']))).toBe(intact);
  });

  it('runs each chapter until the next one starts, in time order', () => {
    const timeline = [event('sweep', 2.2, 3), event('axes', 0, 0.8), event('curve', 0.8, 1), event('secant', 1.8, 0.4)];
    const chapters = [chapter('one', ['axes', 'curve']), chapter('three', ['sweep']), chapter('two', ['secant']), chapter('still', ['note'])];
    expect(chapterTime(chapters[0], timeline)).toEqual([0, 1.8]);
    expect(chapterTime(chapters[3], timeline)).toBeNull();
    expect(chapterRibbon(chapters, timeline).map((part) => [part.chapter.id, part.number, part.start, part.end]))
      .toEqual([['one', 1, 0, 1.8], ['two', 3, 1.8, 2.2], ['three', 2, 2.2, 5.2]]);
  });

  it('gives chapters that start together their own length', () => {
    const timeline = [event('a', 1, 2), event('b', 1, 1)];
    expect(chapterRibbon([chapter('one', ['a']), chapter('two', ['b'])], timeline).map((part) => [part.start, part.end])).toEqual([[1, 3], [1, 2]]);
  });

  it('frames its blocks with room for the title', () => {
    expect(chapterFrame([{ x: 10, y: 50, width: 100, height: 40 }, { x: 200, y: 100, width: 50, height: 40 }]))
      .toEqual({ x: -2, y: 20, width: 264, height: 132 });
    expect(chapterFrame([])).toBeNull();
  });
});
