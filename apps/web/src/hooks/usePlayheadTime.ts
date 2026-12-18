import { useCallback, useSyncExternalStore } from 'react';
import type { StudioTransport } from '../transport/studioTransport';

export type PlayheadSource = Pick<StudioTransport, 'getTime' | 'subscribeTime'>;

/** Only mount this hook in a view that actually presents the live playhead. */
export function usePlayheadTime(transport: PlayheadSource): number {
  return useSyncExternalStore(transport.subscribeTime, transport.getTime, transport.getTime);
}

const noSubscription = () => () => {};

/** A still preview only needs to update when the playhead enters or leaves the still's time window. */
export function usePlayheadAtTime(transport: PlayheadSource, time: number | null): boolean {
  const matches = useCallback(() => time !== null && Math.abs(time - transport.getTime()) < 0.02, [time, transport]);
  return useSyncExternalStore(time === null ? noSubscription : transport.subscribeTime, matches, matches);
}
