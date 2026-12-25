import { describe, expect, it } from 'vitest';
import { inPart, partText, smallerPart } from './renderPart';
import type { Chapter, TimelineEvent } from './types';

const event = (nodeId: string, start: number, duration: number) => ({ id: nodeId, nodeId, start, duration }) as TimelineEvent;
const chapter = (id: string, nodeIds: string[]): Chapter => ({ id, name: id, color: '#7ea6cf', nodeIds });
const timeline = [event('a', 0, 4), event('b', 4, 6), event('c', 10, 20)];

describe('parts of a scene', () => {
  it('names and tests a part', () => {
    expect(partText({ start: 5, end: 10.256 })).toBe('5.00–10.26 s');
    expect([4.9, 5, 7, 10, 10.1].map((time) => inPart(time, { start: 5, end: 10 }))).toEqual([false, true, true, true, false]);
  });

  it('suggests the loop range, then the chapter at the cursor, then a few seconds', () => {
    const chapters = [chapter('one', ['a']), chapter('two', ['b'])];
    expect(smallerPart(5, { in: 1, out: 3 }, chapters, timeline)).toEqual({ start: 1, end: 3 });
    expect(smallerPart(5, { in: 0, out: 0 }, chapters, timeline)).toEqual({ start: 4, end: 10 });
    expect(smallerPart(12, { in: 0, out: 0 }, chapters, timeline)).toEqual({ start: 12, end: 17 });
    expect(smallerPart(29, { in: 0, out: 0 }, chapters, timeline)).toEqual({ start: 25, end: 30 });
    // A chapter that is the whole scene would not help.
    expect(smallerPart(5, { in: 0, out: 0 }, [chapter('all', ['a', 'b', 'c'])], timeline)).toEqual({ start: 5, end: 10 });
  });
});
