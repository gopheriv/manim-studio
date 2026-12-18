import { describe, expect, it } from 'vitest';
import { getTimelineView, playheadPercent, projectilePathTargets, timelinePercent } from './timeline';
import type { StudioEdge, StudioNode } from './types';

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
