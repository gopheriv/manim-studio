import type { StudioEdge, StudioNode } from './types';

export type TimelineView = {
  duration: number;
  visibleDuration: number;
  viewStart: number;
};

export function getTimelineView(duration: number, zoomFactor: number, playheadTime: number): TimelineView {
  const totalDuration = Math.max(4, duration);
  const zoom = Math.min(4, Math.max(1, zoomFactor));
  const visibleDuration = totalDuration / zoom;
  const boundedPlayhead = Math.min(totalDuration, Math.max(0, playheadTime));
  const viewStart = Math.max(0, Math.min(totalDuration - visibleDuration, boundedPlayhead - visibleDuration / 2));
  return { duration: totalDuration, visibleDuration, viewStart };
}

export function timelinePercent(time: number, viewStart: number, visibleDuration: number): number {
  return ((time - viewStart) / visibleDuration) * 100;
}

export function playheadPercent(time: number, viewStart: number, visibleDuration: number): number {
  return Math.max(0, Math.min(100, timelinePercent(time, viewStart, visibleDuration)));
}

/** Targets whose path input is wired directly to an analytic projectile. */
export function projectilePathTargets(nodes: StudioNode[], edges: StudioEdge[]): Set<string> {
  const sources = new Set<string>();
  for (const node of nodes) if (node.data.componentId === 'physics.projectile_path') sources.add(node.id);
  const targets = new Set<string>();
  for (const edge of edges) if (edge.targetHandle === 'path' && sources.has(edge.source)) targets.add(edge.target);
  return targets;
}
