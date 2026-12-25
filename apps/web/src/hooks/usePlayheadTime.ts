import { useCallback, useSyncExternalStore } from 'react';
import { inPart } from '../renderPart';
import type { StudioTransport } from '../transport/studioTransport';
import type { TimeRange } from '../types';

export type PlayheadSource = Pick<StudioTransport, 'getTime' | 'subscribeTime'>;

/** Only mount this hook in a view that actually presents the live playhead. */
export function usePlayheadTime(transport: PlayheadSource): number {
  return useSyncExternalStore(transport.subscribeTime, transport.getTime, transport.getTime);
}

const noSubscription = () => () => {};

/** Whether the playhead is inside a part of the timeline; always true without one. */
export function usePlayheadInPart(transport: PlayheadSource, part: TimeRange | null): boolean {
  const start = part?.start;
  const end = part?.end;
  const inside = useCallback(() => start === undefined || end === undefined || inPart(transport.getTime(), { start, end }), [end, start, transport]);
  return useSyncExternalStore(part ? transport.subscribeTime : noSubscription, inside, inside);
}

/** A still preview only needs to update when the playhead enters or leaves the still's time window. */
export function usePlayheadAtTime(transport: PlayheadSource, time: number | null): boolean {
  const matches = useCallback(() => time !== null && Math.abs(time - transport.getTime()) < 0.02, [time, transport]);
  return useSyncExternalStore(time === null ? noSubscription : transport.subscribeTime, matches, matches);
}
