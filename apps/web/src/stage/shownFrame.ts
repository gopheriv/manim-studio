import { useEffect, useState } from 'react';
import { create } from 'zustand';
import { api } from '../api';
import { useLive } from '../live/LiveContext';
import { toProjectDocument, useStudio } from '../store';
import type { EvaluatedObject, EvaluatedScene } from '../types';

/** The frame that Fast geometry shows; undefined while it is not on screen. */
const useShown = create<{ frame: EvaluatedScene | null | undefined }>(() => ({ frame: undefined }));
export const showFrame = (frame: EvaluatedScene | null | undefined) => useShown.setState({ frame });

const SETTLE_MS = 200;

/** One object at the time cursor. Without Fast geometry on screen the API is asked, once the cursor and the scene rest. */
export function useObjectNow(nodeId: string, wanted: boolean): EvaluatedObject | undefined {
  const frame = useShown((state) => wanted ? state.frame : null);
  const clock = useLive()?.clock;
  const [asked, setAsked] = useState<EvaluatedScene | null>(null);
  const missing = wanted && frame === undefined;
  useEffect(() => {
    if (!missing || !clock) return;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let request: AbortController | undefined;
    const ask = () => {
      clearTimeout(timer);
      request?.abort();
      timer = setTimeout(() => {
        const { graph, timeline, scene } = toProjectDocument(useStudio.getState());
        request = new AbortController();
        // A scene that cannot be evaluated has its reason in the check row.
        api.evaluate(graph, timeline, scene, clock.getTime(), request.signal).then(setAsked, () => {});
      }, SETTLE_MS);
    };
    ask();
    const stops = [clock.subscribeTime(ask), useStudio.subscribe((next, before) => { if (next.nodes !== before.nodes || next.timeline !== before.timeline) ask(); })];
    return () => { clearTimeout(timer); request?.abort(); stops.forEach((stop) => stop()); };
  }, [clock, missing]);
  return (missing ? asked : frame)?.objects.find((object) => object.nodeId === nodeId);
}
