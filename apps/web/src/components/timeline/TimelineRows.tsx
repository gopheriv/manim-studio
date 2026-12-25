import { memo, useCallback, useEffect, useMemo, useRef, useState, type CSSProperties, type KeyboardEvent as ReactKeyboardEvent, type PointerEvent as ReactPointerEvent } from 'react';
import { Plus, Volume2, VolumeX, X } from 'lucide-react';
import { bypassedNodes } from '../../bypass';
import { animationGroupOwners, isTimelineAnimation } from '../../connectionValidation';
import { useLivePart, useLiveText } from '../../live/LiveContext';
import { ease } from '../../live/scene';
import { snapTime, wordStartingAt, type SnapTarget, type SpokenWord } from '../../live/words';
import { INK } from '../../live/wires';
import { EASINGS, easingShape, patchEvent, projectilePathTargets, timelineOrder, timelinePercent } from '../../timeline';
import type { AudioClip, StudioEdge, StudioNode, TimelineEvent, ValidationIssue } from '../../types';
import { blockTitle } from '../canvas/StudioNodeView';
import { TimeCell } from './TimeCell';

type ClipDrag = {
  kind: 'event' | 'audio';
  part: 'start' | 'end';
  id: string;
  pointerId: number;
  x: number;
  start: number;
  duration: number;
  trackWidth: number;
  /** The start, or the duration when the end is dragged. */
  value: number;
  moved: boolean;
};

const DRAG_THRESHOLD_PX = 3;
const SNAP_PX = 8;
const MIN_DURATION = 0.1;
const NUDGE = 0.05;

type TimelineRowsProps = {
  nodes: StudioNode[];
  edges: StudioEdge[];
  events: TimelineEvent[];
  audioTracks: AudioClip[];
  words: SpokenWord[];
  magnet: boolean;
  issue?: ValidationIssue;
  selectedNodeId: string | null;
  onChange: (events: TimelineEvent[], mergeKey?: string) => void;
  onUpdateAudioClip?: (clipId: string, patch: Partial<AudioClip>) => void;
  onSelect: (id: string | null) => void;
  onDelete: (id: string) => void;
  onOpenAudio?: () => void;
  onSnap: (target: SnapTarget | null) => void;
  /** Says which word a clip was dropped on. */
  onSnapped: (text: string) => void;
  viewStart: number;
  visibleDuration: number;
  trackWidth: number;
  diagnosticId: string;
};

/** Lit while the time cursor is inside the clip. */
function useRunning(start: number, end: number): boolean {
  return useLiveText((time, live) => !live?.isHeld && time >= start && time < end ? 'on' : '') === 'on';
}

function EventClip({ node, event, start, duration, dragging, tint, selected, words, viewStart, visibleDuration, trackWidth, onPointerDown, onPointerMove, onPointerUp, onPointerCancel, onSelect, onNudge }: {
  node: StudioNode; event: TimelineEvent; start: number; duration: number; dragging: boolean; tint: string; selected: boolean; words: SpokenWord[];
  viewStart: number; visibleDuration: number; trackWidth: number;
  onPointerDown: (event: ReactPointerEvent<HTMLButtonElement>, part: 'start' | 'end') => void;
  onPointerMove: (event: ReactPointerEvent<HTMLButtonElement>) => void;
  onPointerUp: (event: ReactPointerEvent<HTMLButtonElement>) => void;
  onPointerCancel: (event: ReactPointerEvent<HTMLButtonElement>) => void;
  onSelect: () => void;
  onNudge: (event: ReactKeyboardEvent<HTMLButtonElement>) => void;
}) {
  const running = useRunning(start, start + duration);
  const title = blockTitle(node.data);
  const word = wordStartingAt(words, start);
  const width = (duration / visibleDuration) * trackWidth;
  const tip = `${title}, starts at ${start.toFixed(2)} s${word ? ` on “${word.text}”` : ''}, lasts ${duration.toFixed(2)} s. Arrow keys move it, Shift and arrow keys change its length`;
  return (
    <button type="button" className={`clip timeline-clip${selected ? ' on' : ''}${running ? ' live' : ''}${dragging ? ' is-dragging' : ''}`} title={tip} aria-label={tip}
      style={{ left: `${timelinePercent(start, viewStart, visibleDuration)}%`, width: `${(duration / visibleDuration) * 100}%`, '--tint': tint } as CSSProperties}
      onPointerDown={(pointer) => onPointerDown(pointer, (pointer.target as Element).closest('.grip') ? 'end' : 'start')}
      onPointerMove={onPointerMove} onPointerUp={onPointerUp} onPointerCancel={onPointerCancel} onClick={onSelect} onKeyDown={onNudge}>
      <svg className="shape" viewBox="0 0 100 24" preserveAspectRatio="none" aria-hidden="true"><path d={easingShape((u) => ease(event.easing, u))} /></svg>
      {width > title.length * 6.2 + 12 && <span className="clip-text">{title}</span>}
      {word && <span className="pin" />}
      <span className="grip" />
    </button>
  );
}

// Only the clips' running state follows playback. Rows reconcile when their data or the visible part changes.
export const TimelineRows = memo(function TimelineRows({
  nodes, edges, events, audioTracks, words, magnet, issue, selectedNodeId, viewStart, visibleDuration, trackWidth, diagnosticId,
  onChange, onUpdateAudioClip, onSelect, onDelete, onOpenAudio, onSnap, onSnapped,
}: TimelineRowsProps) {
  const tints = useLivePart((live) => live?.tints);
  const [clipDrag, setClipDrag] = useState<ClipDrag | null>(null);
  const suppressClickRef = useRef(false);
  const diagnosticControl = useRef<HTMLInputElement | HTMLSelectElement | HTMLButtonElement | null>(null);
  const setDiagnosticControl = useCallback((element: HTMLInputElement | HTMLSelectElement | HTMLButtonElement | null) => {
    diagnosticControl.current = element;
  }, []);

  useEffect(() => {
    if (!issue) return;
    const control = diagnosticControl.current;
    control?.scrollIntoView({ block: 'nearest' });
    control?.focus({ preventScroll: true });
  }, [issue]);

  const draggingClip = clipDrag !== null;
  useEffect(() => {
    if (!draggingClip) return;
    const cancel = (event: KeyboardEvent) => {
      if (event.key !== 'Escape') return;
      event.preventDefault();
      event.stopPropagation();
      setClipDrag(null);
      onSnap(null);
    };
    window.addEventListener('keydown', cancel, true);
    return () => window.removeEventListener('keydown', cancel, true);
  }, [draggingClip, onSnap]);

  const eventByNodeId = useMemo(() => {
    const index = new Map<string, TimelineEvent>();
    for (const event of events) {
      if (!index.has(event.nodeId)) index.set(event.nodeId, event);
    }
    return index;
  }, [events]);
  const animationNodes = useMemo(() => {
    const owners = animationGroupOwners(nodes, edges);
    return timelineOrder(nodes.filter((node) => !owners.has(node.id) && isTimelineAnimation(node.data)), eventByNodeId);
  }, [nodes, edges, eventByNodeId]);
  const sources = useMemo(() => {
    const byId = new Map(nodes.map((node) => [node.id, node]));
    const index = new Map<string, StudioNode>();
    for (const edge of edges) {
      const source = byId.get(edge.source);
      if (source && !index.has(edge.target)) index.set(edge.target, source);
    }
    return index;
  }, [nodes, edges]);
  const projectileTargets = useMemo(() => projectilePathTargets(nodes, edges), [nodes, edges]);

  const snapFor = (value: number, id: string, width: number) =>
    magnet ? snapTime(value, (SNAP_PX / width) * visibleDuration, words, events, id) : null;

  const startClipDrag = (event: ReactPointerEvent<HTMLButtonElement>, kind: 'event' | 'audio', part: 'start' | 'end', id: string, start: number, duration: number) => {
    if (event.button !== 0) return;
    const width = event.currentTarget.parentElement?.getBoundingClientRect().width ?? 0;
    if (!(width > 0)) return;
    event.currentTarget.setPointerCapture?.(event.pointerId);
    setClipDrag({ kind, part, id, pointerId: event.pointerId, x: event.clientX, start, duration, trackWidth: width, value: part === 'end' ? duration : start, moved: false });
  };

  const moveClipDrag = (event: ReactPointerEvent<HTMLButtonElement>) => {
    if (!clipDrag || event.pointerId !== clipDrag.pointerId) return;
    const deltaPx = event.clientX - clipDrag.x;
    if (!clipDrag.moved && Math.abs(deltaPx) <= DRAG_THRESHOLD_PX) return;
    const from = clipDrag.part === 'end' ? clipDrag.start + clipDrag.duration : clipDrag.start;
    const raw = from + (deltaPx / clipDrag.trackWidth) * visibleDuration;
    // Shift drags in hundredths of a second and lets go of words and edges.
    const target = event.shiftKey ? null : snapFor(raw, clipDrag.id, clipDrag.trackWidth);
    const step = event.shiftKey ? 100 : 20;
    const at = Math.max(0, target ? target.time : Math.round(raw * step) / step);
    const value = clipDrag.part === 'end' ? Math.max(MIN_DURATION, Math.round((at - clipDrag.start) * 100) / 100) : at;
    onSnap(target);
    if (value !== clipDrag.value || !clipDrag.moved) setClipDrag({ ...clipDrag, value, moved: true });
  };

  const endClipDrag = (event: ReactPointerEvent<HTMLButtonElement>, commit: boolean) => {
    if (!clipDrag || event.pointerId !== clipDrag.pointerId) return;
    if (event.currentTarget.hasPointerCapture?.(event.pointerId)) event.currentTarget.releasePointerCapture(event.pointerId);
    const { kind, part, id, value, moved, start, duration } = clipDrag;
    setClipDrag(null);
    onSnap(null);
    if (!moved) return;
    suppressClickRef.current = true;
    if (!commit || value === (part === 'end' ? duration : start)) return;
    if (kind === 'event') {
      onChange(patchEvent(events, id, part === 'end' ? { duration: value } : { start: value }));
      const node = nodes.find((item) => item.id === events.find((entry) => entry.id === id)?.nodeId);
      const word = magnet && !event.shiftKey ? wordStartingAt(words, part === 'end' ? start + value : value) : null;
      if (node && word) onSnapped(`${blockTitle(node.data)} ${part === 'end' ? 'ends' : 'starts'} on “${word.text}”`);
    } else {
      onUpdateAudioClip?.(id, { start: value });
    }
  };

  const handleClipClick = (action: () => void) => {
    if (suppressClickRef.current) {
      suppressClickRef.current = false;
      return;
    }
    action();
  };

  const nudge = (event: TimelineEvent) => (key: ReactKeyboardEvent<HTMLButtonElement>) => {
    const by = key.key === 'ArrowRight' ? NUDGE : key.key === 'ArrowLeft' ? -NUDGE : 0;
    if (!by || key.ctrlKey || key.metaKey || key.altKey) return;
    key.preventDefault();
    key.stopPropagation();
    onChange(patchEvent(events, event.id, key.shiftKey ? { duration: event.duration + by } : { start: event.start + by }), `nudge-${event.id}`);
  };

  if (!animationNodes.length && !audioTracks.length) {
    return <div className="timeline-empty">Add an animation block, such as Create, to put an object on the timeline.</div>;
  }
  const out = bypassedNodes(nodes, edges);
  return (
    <div className="timeline-rows">
      {animationNodes.map((node) => {
        const event = eventByNodeId.get(node.id);
        const source = sources.get(node.id);
        const primary = Boolean(issue && (issue.eventId ? event?.id === issue.eventId : node.id === issue.nodeId));
        const affected = primary || Boolean(event && issue?.relatedEventId === event.id);
        const describeIssue = affected ? diagnosticId : undefined;
        const focusEasing = issue?.code === 'timeline.physics_easing';
        const usesAnalyticProjectile = node.data.kind === 'move_along_path' && projectileTargets.has(node.id);
        const drag = event && clipDrag?.kind === 'event' && clipDrag.id === event.id && clipDrag.moved ? clipDrag : null;
        const start = drag?.part === 'start' ? drag.value : event?.start ?? 0;
        const duration = drag?.part === 'end' ? drag.value : event?.duration ?? 0;
        const tint = tints?.get(node.id) ?? INK;
        const selected = selectedNodeId === node.id || (source !== undefined && selectedNodeId === source.id);
        return (
          <div className={`timeline-row${selected ? ' row-selected' : ''}${affected ? ' row-diagnostic' : ''}${out.has(node.id) ? ' is-out' : ''}`} key={node.id} title={out.has(node.id) ? 'Muted: not in the video' : undefined}>
            <div className="track">
              <button type="button" className="who" aria-pressed={selected} title={source ? `${source.data.name}, shown with ${node.data.name}` : node.data.name} onClick={() => onSelect(source?.id ?? node.id)}>
                <span className="swatch" style={{ background: tint }} /><span className="cut">{source?.data.name ?? node.data.name}</span>
              </button>
              {event && <>
                <TimeCell label={`${node.data.name} start`} value={start} min={0} describedBy={describeIssue} inputRef={primary && !focusEasing ? setDiagnosticControl : undefined}
                  onValue={(value) => onChange(patchEvent(events, event.id, { start: value }), `start-${event.id}`)} />
                <TimeCell label={`${node.data.name} duration`} value={duration} min={MIN_DURATION}
                  onValue={(value) => onChange(patchEvent(events, event.id, { duration: value }), `duration-${event.id}`)} />
              </>}
            </div>
            <div className="lane">
              {event ? (
                <EventClip node={node} event={event} start={start} duration={duration} dragging={drag !== null} tint={tint} selected={selectedNodeId === node.id} words={words}
                  viewStart={viewStart} visibleDuration={visibleDuration} trackWidth={trackWidth}
                  onPointerDown={(pointer, part) => startClipDrag(pointer, 'event', part, event.id, event.start, event.duration)}
                  onPointerMove={moveClipDrag} onPointerUp={(pointer) => endClipDrag(pointer, true)} onPointerCancel={(pointer) => endClipDrag(pointer, false)}
                  onSelect={() => handleClipClick(() => onSelect(node.id))} onNudge={nudge(event)} />
              ) : (
                <button type="button" className="add-event-inline" ref={primary ? setDiagnosticControl : undefined} aria-describedby={describeIssue}
                  onClick={() => onChange([...events, {
                    id: crypto.randomUUID(), nodeId: node.id, start: events.reduce((end, item) => Math.max(end, item.start + item.duration), 0), duration: 1, easing: 'linear',
                  }])}><Plus size={12} /> Add {node.data.name} to the timeline</button>
              )}
            </div>
            {event && <div className={`row-tools${affected && focusEasing ? ' is-open' : ''}`}>
              {/* Easing is set in the properties panel. It is offered here only to fix a schedule the easing broke. */}
              {affected && focusEasing && <select ref={primary ? setDiagnosticControl : undefined} aria-describedby={describeIssue} aria-label={`${node.data.name} easing`}
                title={usesAnalyticProjectile ? 'Projectile motion requires linear easing; choose Linear to restore a valid schedule.' : 'Animation easing'} value={event.easing ?? 'linear'}
                onChange={(change) => onChange(patchEvent(events, event.id, { easing: change.target.value as NonNullable<TimelineEvent['easing']> }))}>
                {usesAnalyticProjectile && event.easing && event.easing !== 'linear' && <option value={event.easing} disabled>{event.easing.replaceAll('_', ' ')}</option>}
                {EASINGS.filter(([id]) => !usesAnalyticProjectile || id === 'linear').map(([id, label]) => <option key={id} value={id}>{label}</option>)}
              </select>}
              <button type="button" className="icon mini" title="Remove event" aria-label={`Remove ${node.data.name} from the timeline`} onClick={() => onDelete(event.id)}><X size={12} /></button>
            </div>}
          </div>
        );
      })}

      {audioTracks.map((clip) => {
        const dragging = clipDrag?.kind === 'audio' && clipDrag.id === clip.id && clipDrag.moved;
        const start = dragging ? clipDrag.value : clip.start;
        const Icon = clip.muted ? VolumeX : Volume2;
        return (
          <div className={`timeline-row audio-track-row${clip.muted ? ' audio-muted' : ''}`} key={`audio-${clip.id}`}>
            <div className="track">
              <button type="button" className="who" onClick={() => onOpenAudio?.()} title={`${clip.label}: ${clip.kind}, volume ${Math.round(clip.volume * 100)}%. Open Audio to edit it`}>
                <Icon size={12} aria-hidden="true" /><span className="cut">{clip.label}</span>
              </button>
              <span className="time mono">{start.toFixed(2)}</span><span className="time mono">{clip.duration.toFixed(2)}</span>
            </div>
            <div className="lane">
              <button type="button" className={`clip timeline-clip clip-audio kind-${clip.kind}${dragging ? ' is-dragging' : ''}`} aria-label={`${clip.label}, ${clip.kind}, starts at ${start.toFixed(2)} s, lasts ${clip.duration.toFixed(2)} s. Drag to move, press to edit in Audio`}
                style={{ left: `${timelinePercent(start, viewStart, visibleDuration)}%`, width: `${(clip.duration / visibleDuration) * 100}%` }}
                onPointerDown={(pointer) => startClipDrag(pointer, 'audio', 'start', clip.id, clip.start, clip.duration)}
                onPointerMove={moveClipDrag} onPointerUp={(pointer) => endClipDrag(pointer, true)} onPointerCancel={(pointer) => endClipDrag(pointer, false)}
                onClick={() => handleClipClick(() => onOpenAudio?.())}>
                <span className="clip-text">{clip.label}{clip.captionText ? ' · captions' : ''}</span>
              </button>
            </div>
          </div>
        );
      })}
    </div>
  );
});
