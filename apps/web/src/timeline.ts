import type { StudioEdge, StudioNode, TimelineEvent } from './types';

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

/** The time the timeline shows: a little more than the scene lasts, so a clip can be dragged past the end. */
export function timelineExtent(end: number): number {
  return Math.max(6, Math.ceil(end + 0.4));
}

/** Room for a time label such as "190 s": 12px mono characters are 7.2px wide, plus the tick and its padding. */
const tickLabelWidth = (time: number) => `${time} s`.length * 7.2 + 6;
const TICK_STEPS = [1, 2, 5, 10, 20, 30, 60, 120, 300, 600, 1200, 1800, 3600];

/** Time labels for the visible part: as many as fit side by side; a label that would be cut off at the end is left out. */
export function timelineTicks(viewStart: number, visibleDuration: number, trackWidth: number): { time: number; label: string }[] {
  const end = viewStart + visibleDuration;
  const pixels = trackWidth / visibleDuration;
  const finest = visibleDuration > 60 ? 10 : visibleDuration > 28 ? 5 : visibleDuration > 14 ? 2 : 1;
  const room = tickLabelWidth(Math.floor(end)) + 8;
  const every = TICK_STEPS.find((step) => step >= finest && step * pixels >= room) ?? Math.ceil(room / pixels / 3600) * 3600;
  const first = Math.ceil(viewStart / every);
  const count = Math.max(0, Math.floor(end / every - 1e-6) - first + 1);
  return Array.from({ length: count }, (_, index) => {
    const time = (first + index) * every;
    return { time, label: (time - viewStart) * pixels + tickLabelWidth(time) <= trackWidth ? `${time} s` : '' };
  });
}

export type EventPatch = Partial<Pick<TimelineEvent, 'start' | 'duration' | 'easing'>>;
const MIN_DURATION = 0.1;
const cents = (value: number) => Math.round(value * 100) / 100;

export function patchEvent(events: readonly TimelineEvent[], id: string, patch: EventPatch): TimelineEvent[] {
  return events.map((event) => event.id !== id ? event : {
    ...event, ...patch,
    ...(patch.start === undefined ? {} : { start: Math.max(0, cents(patch.start)) }),
    ...(patch.duration === undefined ? {} : { duration: Math.max(MIN_DURATION, cents(patch.duration)) }),
  });
}

/** Rows in the order they start; animations that are not on the timeline come last. */
export function timelineOrder(nodes: readonly StudioNode[], events: ReadonlyMap<string, TimelineEvent>): StudioNode[] {
  return nodes.map((node, index) => ({ node, index, start: events.get(node.id)?.start ?? Infinity }))
    .sort((left, right) => (left.start === right.start ? left.index - right.index : left.start - right.start))
    .map((item) => item.node);
}

/** The easing curve as a filled shape in a 100 by 24 box. */
export function easingShape(progress: (u: number) => number): string {
  let path = 'M0 24';
  for (let step = 0; step <= 20; step++) path += `L${step * 5} ${(23 - 21 * progress(step / 20)).toFixed(1)}`;
  return `${path}L100 24Z`;
}

export const EASINGS: ReadonlyArray<[NonNullable<TimelineEvent['easing']>, string]> = [
  ['linear', 'Linear'], ['smooth', 'Smooth'], ['ease_in_sine', 'Ease in'], ['ease_out_sine', 'Ease out'], ['ease_in_out_sine', 'Ease in/out'],
];

/** The event that times a block: its own, or for an object the first animation that uses it. */
export function timingOf(nodeId: string, edges: readonly StudioEdge[], events: readonly TimelineEvent[]): TimelineEvent | undefined {
  const own = events.find((event) => event.nodeId === nodeId);
  if (own) return own;
  const users = new Set(edges.filter((edge) => edge.source === nodeId).map((edge) => edge.target));
  return events.filter((event) => users.has(event.nodeId)).sort((left, right) => left.start - right.start)[0];
}
