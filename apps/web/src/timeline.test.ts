import { describe, expect, it } from 'vitest';
import { getTimelineView, playheadPercent, timelinePercent } from './timeline';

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
