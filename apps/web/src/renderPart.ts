import { chapterTime } from './chapters';
import type { Chapter, TimelineEvent, TimeRange } from './types';

const SAME_TIME = 1e-4;
/** The API refuses anything shorter. */
export const SHORTEST_PART = 0.1;
const AROUND_CURSOR = 5;

export const partText = ({ start, end }: TimeRange) => `${start.toFixed(2)}–${end.toFixed(2)} s`;

export const inPart = (time: number, part: TimeRange) => time >= part.start - SAME_TIME && time <= part.end + SAME_TIME;

/** What to draw when the whole scene is too much: the loop range, the chapter at the time cursor, or a few seconds from it. */
export function smallerPart(time: number, loop: { in: number; out: number }, chapters: readonly Chapter[], timeline: readonly TimelineEvent[]): TimeRange {
  if (loop.out - loop.in >= SHORTEST_PART) return { start: loop.in, end: loop.out };
  const end = timeline.reduce((last, event) => Math.max(last, event.start + event.duration), 0);
  for (const chapter of chapters) {
    const own = chapterTime(chapter, timeline);
    if (own && time >= own[0] && time < own[1] && own[1] - own[0] < end - SAME_TIME) return { start: own[0], end: own[1] };
  }
  const start = Math.max(0, Math.min(time, end - AROUND_CURSOR));
  return { start, end: Math.min(end, start + AROUND_CURSOR) };
}
