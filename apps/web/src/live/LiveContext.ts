import { createContext, createElement, useCallback, useContext, useLayoutEffect, useState, useSyncExternalStore, type ReactNode } from 'react';
import type { PlayheadSource } from '../hooks/usePlayheadTime';
import type { StudioEdge, StudioNode } from '../types';
import type { ActiveSpan } from './active';
import type { Follower } from './followers';
import type { HeldValues, LiveScene } from './scene';
import type { WireSpan } from './wires';

/** What every view needs to show the scene as it is at the time cursor. */
export type Live = {
  clock: PlayheadSource;
  /** Where the last animation or sound ends. */
  duration: number;
  /** The blocks, with a parameter that is being dragged already changed. */
  nodes: StudioNode[];
  edges: StudioEdge[];
  scene: LiveScene;
  followers: Follower[];
  held: HeldValues;
  isHeld: boolean;
  /** Holds a tracker at a value while the video stays where it is. */
  hold: (trackerId: string, value: number) => void;
  release: () => void;
  /** Tries a parameter value on the stage without saving it. */
  slide: (nodeId: string, name: string, value: number) => void;
  /** Saves the value tried last, as one undo step. */
  settle: () => void;
  /** A tracker's held value, or its value in the video at `time`. */
  valueAt: (trackerId: string, time: number) => number;
  /** A tracker's value in the video, whether or not it is held. */
  motionAt: (trackerId: string, time: number) => number;
  tints: ReadonlyMap<string, string>;
  spans: ReadonlyMap<string, WireSpan[]>;
  heldWires: ReadonlySet<string>;
  /** When each block is in the picture or runs. */
  active: ReadonlyMap<string, ActiveSpan[]>;
};

/** Holds the latest `Live` without re-rendering anybody by itself, so that a card can wait for the part it shows. */
function createLiveStore(first: Live | null) {
  let live = first;
  const readers = new Set<() => void>();
  return {
    get: () => live,
    set: (next: Live | null) => {
      if (next === live) return;
      live = next;
      readers.forEach((reader) => reader());
    },
    subscribe: (reader: () => void) => { readers.add(reader); return () => { readers.delete(reader); }; },
  };
}

const LiveContext = createContext<Live | null>(null);
const LiveStoreContext = createContext(createLiveStore(null));

export function LiveProvider({ value, children }: { value: Live; children: ReactNode }) {
  const [store] = useState(() => createLiveStore(value));
  useLayoutEffect(() => store.set(value), [store, value]);
  return createElement(LiveStoreContext.Provider, { value: store }, createElement(LiveContext.Provider, { value }, children));
}

/** Everything about the live scene. The view re-renders on every step of a drag; where there are many, use `useLivePart`. */
export const useLive = () => useContext(LiveContext);

/** One part of the live scene. The view only re-renders when that part changes, so `read` must not build a new object. */
export function useLivePart<T>(read: (live: Live | null) => T): T {
  const store = useContext(LiveStoreContext);
  const snapshot = () => read(store.get());
  return useSyncExternalStore(store.subscribe, snapshot, snapshot);
}

const STILL: PlayheadSource = { getTime: () => 0, subscribeTime: () => () => {} };

/** Something derived from the time cursor. The view only re-renders when the text changes, not on every frame. */
export function useLiveText(read: (time: number, live: Live | null) => string): string {
  const store = useContext(LiveStoreContext);
  const clock = useLivePart((live) => live?.clock) ?? STILL;
  const subscribe = useCallback((reader: () => void) => {
    const stops = [clock.subscribeTime(reader), store.subscribe(reader)];
    return () => stops.forEach((stop) => stop());
  }, [clock, store]);
  const snapshot = () => read(clock.getTime(), store.get());
  return useSyncExternalStore(subscribe, snapshot, snapshot);
}
