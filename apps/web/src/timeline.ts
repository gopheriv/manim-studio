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
