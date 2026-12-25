import { createContext, useContext, useSyncExternalStore } from 'react';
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

export const LiveContext = createContext<Live | null>(null);
export const useLive = () => useContext(LiveContext);

const STILL: PlayheadSource = { getTime: () => 0, subscribeTime: () => () => {} };

/** Something derived from the time cursor. The view only re-renders when the text changes, not on every frame. */
export function useLiveText(read: (time: number) => string): string {
  const clock = useLive()?.clock ?? STILL;
  const snapshot = () => read(clock.getTime());
  return useSyncExternalStore(clock.subscribeTime, snapshot, snapshot);
}
