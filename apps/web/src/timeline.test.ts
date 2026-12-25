import { describe, expect, it } from 'vitest';
import { easingShape, getTimelineView, patchEvent, playheadPercent, projectilePathTargets, timelineExtent, timelineOrder, timelinePercent, timelineTicks, timingOf } from './timeline';
import type { StudioEdge, StudioNode, TimelineEvent } from './types';

describe('time labels', () => {
  const labels = (...args: Parameters<typeof timelineTicks>) => timelineTicks(...args).map((tick) => tick.label).filter(Boolean);

  it('never overlap or run past the end, however long the lesson and narrow the panel', () => {
    for (const duration of [6, 15, 30, 61, 195, 900, 7200]) for (const width of [180, 340, 440, 900, 1600]) for (const start of [0, 3.7, 118.2]) {
      const placed = timelineTicks(start, duration, width).filter((tick) => tick.label)
        .map((tick) => { const left = (tick.time - start) * (width / duration); return { left, right: left + tick.label.length * 7.2 + 6 }; });
      for (let index = 1; index < placed.length; index += 1) expect(placed[index].left).toBeGreaterThan(placed[index - 1].right);
      for (const { right } of placed) expect(right).toBeLessThanOrEqual(width);
    }
  });

  it('stay as close together as before where there is room', () => {
    expect(labels(0, 6, 700)).toEqual(['0 s', '1 s', '2 s', '3 s', '4 s', '5 s']);
    expect(labels(0, 195, 440)).toEqual(['0 s', '30 s', '60 s', '90 s', '120 s', '150 s']);
    expect(labels(0, 195, 1200)).toEqual(Array.from({ length: 19 }, (_, index) => `${index * 10} s`));
  });
});

describe('timeline view', () => {
  it('fits the full composition at 1x zoom', () => {
    expect(getTimelineView(12, 1, 8)).toEqual({ duration: 12, visibleDuration: 12, viewStart: 0 });
  });

  it('keeps the playhead centered while zoomed and clamps at the ends', () => {
    expect(getTimelineView(20, 2, 10)).toEqual({ duration: 20, visibleDuration: 10, viewStart: 5 });
    expect(getTimelineView(20, 2, 0).viewStart).toBe(0);
    expect(getTimelineView(20, 2, 30).viewStart).toBe(10);
  });

  it('maps clips to the visible window and clamps only the playhead marker', () => {
    expect(timelinePercent(8, 5, 10)).toBe(30);
    expect(timelinePercent(3, 5, 10)).toBe(-20);
    expect(playheadPercent(30, 5, 10)).toBe(100);
  });
});

describe('timeline edits', () => {
  const event = (id: string, nodeId: string, start: number, duration = 1): TimelineEvent => ({ id, nodeId, start, duration, easing: 'linear' });

  it('leaves room after the last clip and never shows less than six seconds', () => {
    expect([0, 5.2, 5.7, 20].map(timelineExtent)).toEqual([6, 6, 7, 21]);
  });

  it('rounds to hundredths and keeps clips on the timeline', () => {
    const events = [event('one', 'a', 1), event('two', 'b', 2)];
    expect(patchEvent(events, 'one', { start: -3 })[0].start).toBe(0);
    expect(patchEvent(events, 'one', { start: 1.23456, duration: 0.01 })[0]).toMatchObject({ start: 1.23, duration: 0.1 });
    expect(patchEvent(events, 'one', { easing: 'smooth' })).toEqual([{ ...events[0], easing: 'smooth' }, events[1]]);
  });

  it('orders rows by start and puts blocks without a clip last', () => {
    const rows = ['late', 'none', 'early'].map((id) => ({ id }) as StudioNode);
    const events = new Map([['late', event('1', 'late', 4)], ['early', event('2', 'early', 1)]]);
    expect(timelineOrder(rows, events).map((row) => row.id)).toEqual(['early', 'late', 'none']);
  });

  it('times an object by the first animation that uses it', () => {
    const edges = [{ id: 'x', source: 'circle', target: 'fade' }, { id: 'y', source: 'circle', target: 'create' }] as StudioEdge[];
    const events = [event('1', 'fade', 3), event('2', 'create', 1)];
    expect(timingOf('circle', edges, events)?.id).toBe('2');
    expect(timingOf('fade', edges, events)?.id).toBe('1');
    expect(timingOf('square', edges, events)).toBeUndefined();
  });

  it('draws an easing from the bottom to the top of the clip', () => {
    expect(easingShape((u) => u)).toMatch(/^M0 24L0 23\.0.*L50 12\.5.*L100 2\.0L100 24Z$/);
  });
});

describe('projectile path easing', () => {
  const node = (id: string, componentId: string): StudioNode => ({
    id, type: 'studio', position: { x: 0, y: 0 },
    data: { componentId, name: id, category: '', description: '', kind: '', parameters: {}, inputs: [], outputs: [] },
  });
  const edge = (id: string, source: string, target: string, targetHandle?: string): StudioEdge => ({
    id, source, target, targetHandle,
  });

  it('restricts only direct projectile path inputs, even with duplicate wires', () => {
    const nodes = [node('p', 'physics.projectile_path'), node('c', 'geometry.curve')];
    const edges = [
      edge('1', 'p', 'move', 'path'), edge('2', 'p', 'move', 'path'),
      edge('3', 'p', 'otherPort', 'object'), edge('4', 'p', 'defaultPort'),
      edge('5', 'c', 'curveMove', 'path'), edge('6', 'missing', 'dangling', 'path'),
    ];
    expect([...projectilePathTargets(nodes, edges)]).toEqual(['move']);
    // Replacing a source or disconnecting the path must immediately restore ordinary easing.
    expect(projectilePathTargets([node('p', 'geometry.curve')], edges).size).toBe(0);
    expect(projectilePathTargets(nodes, edges.slice(2)).size).toBe(0);
  });
});
