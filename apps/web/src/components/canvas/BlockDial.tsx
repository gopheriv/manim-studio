import { useMemo } from 'react';
import { BlockIcon } from '../BlockIcon';
import { isTimelineAnimation } from '../../connectionValidation';
import { useLivePart, useLiveText } from '../../live/LiveContext';
import { curveDial, drawsCurve, gauge, isTracker, POINT, RING, ringPath } from '../../live/dial';
import { numberOf, SECANT } from '../../live/scene';
import { useStudio } from '../../store';
import type { StudioNode, StudioNodeData } from '../../types';

/** How far an animation has run at the time cursor, in whole percent. Null when it is not on the timeline. */
export function useBlockProgress(id: string): number | null {
  const event = useStudio((state) => state.timeline.find((item) => item.nodeId === id));
  const text = useLiveText((time) => event
    ? String(Math.round(Math.min(1, Math.max(0, event.duration > 0 ? (time - event.start) / event.duration : 1)) * 100)) : '');
  return event ? Number(text) : null;
}

/** The small instrument on a block: progress for animations, a gauge for trackers, the live curve for graphs. */
export function BlockDial({ id, data, icon }: { id: string; data: StudioNodeData; icon?: string }) {
  const shown = useLivePart(Boolean);
  const progress = useBlockProgress(id);
  // Only a curve depends on other blocks and on a value that is being dragged.
  const nodes = useLivePart((live) => drawsCurve(data.componentId) ? live?.nodes : undefined);
  const edges = useLivePart((live) => live?.edges);
  const tracker = useLivePart((live) => live?.scene.trackers.find((item) => item.id === id));
  const source = edges?.find((edge) => edge.target === id && edge.targetHandle === 'tracker')?.source ?? null;
  const dial = useMemo(() => {
    if (tracker) return gauge(tracker.lo, tracker.hi);
    const node = nodes?.find((item) => item.id === id) ?? { id, data } as StudioNode;
    return edges ? curveDial(node, nodes ?? [], edges) : null;
  }, [data, edges, id, nodes, tracker]);
  const follows = tracker ? id : source;
  const moving = useLiveText((time, live) => {
    if (!dial || !live || !follows) return '';
    const { line, dot } = dial.live(live.valueAt(follows, time));
    return `${line}|${dot}`;
  });

  if (shown && isTimelineAnimation(data)) {
    return <svg className="dial ring" viewBox="0 0 40 40" width="34" height="34" aria-hidden="true">
      <path className="d-base" d={RING} /><path className="d-live" d={ringPath((progress ?? 0) / 100)} />
    </svg>;
  }
  if (!dial || (isTracker(data.componentId) && !tracker)) {
    return <span className="dial dial-icon" aria-hidden="true"><BlockIcon token={icon} category={data.category} size={18} /></span>;
  }
  const [line, dot] = moving.split('|');
  return <svg className="dial" viewBox="0 0 40 40" width="40" height="40" aria-hidden="true">
    <path className="d-base" d={dial.base} />
    <path className="d-live" d={dial.still + (line ?? '')} />
    {dot && <path className="d-dot" d={dot} />}
  </svg>;
}

/** The value a block shows under its name while the scene plays, or null when it has none that moves. */
export function useBlockReadout(id: string, data: StudioNodeData): string | null {
  const shown = useLivePart(Boolean);
  const progress = useBlockProgress(id);
  const tracker = useLivePart((live) => live?.scene.trackers.find((item) => item.id === id));
  const value = useLiveText((time, live) => tracker && live ? live.valueAt(id, time).toFixed(2).replace('-', '−') : '');
  if (tracker) return `${tracker.symbol} = ${value}`;
  if (!shown) return null;
  if (isTimelineAnimation(data)) return progress === null ? 'Not on the timeline' : `${progress}%`;
  if (data.componentId === 'geometry.axes' || data.componentId === 'geometry.number_plane') {
    const node = { data } as Parameters<typeof numberOf>[0];
    const text = (name: string) => String(numberOf(node, name, 0)).replace('-', '−');
    return 'x_min' in data.parameters && 'x_max' in data.parameters ? `x ${text('x_min')} to ${text('x_max')}` : null;
  }
  // The dial already shows which curve the point is on.
  if (data.componentId === POINT) return '';
  if (data.componentId === SECANT) return `run ${numberOf({ data } as Parameters<typeof numberOf>[0], 'delta', 0).toFixed(2).replace('-', '−')}`;
  return null;
}
