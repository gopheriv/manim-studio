import { memo, useCallback, useEffect, useMemo, useRef, useState, type PointerEvent as ReactPointerEvent } from 'react';
import { Clock3, Plus, Volume2, VolumeX, X } from 'lucide-react';
import { animationGroupOwners, isTimelineAnimation } from '../../connectionValidation';
import { TimelinePlayhead } from './TimelinePlayhead';
import { projectilePathTargets, timelinePercent } from '../../timeline';
import type { AudioClip, StudioEdge, StudioNode, TimelineEvent, ValidationIssue } from '../../types';

type ClipDrag = {
  kind: 'event' | 'audio';
  id: string;
  pointerId: number;
  startClientX: number;
  initialStart: number;
  trackWidth: number;
  previewStart: number;
  moved: boolean;
};

const DRAG_THRESHOLD_PX = 3;

function snapTimelineStart(value: number, fine: boolean): number {
  const step = fine ? 100 : 20;
  return Math.max(0, Math.round(value * step) / step);
}

type TimelineRowsProps = {
  nodes: StudioNode[];
  edges: StudioEdge[];
  events: TimelineEvent[];
  audioTracks: AudioClip[];
  issue?: ValidationIssue;
  selectedNodeId: string | null;
  onChange: (events: TimelineEvent[]) => void;
  onUpdateAudioClip?: (clipId: string, patch: Partial<AudioClip>) => void;
  onSelect: (id: string | null) => void;
  onDelete: (id: string) => void;
  onOpenAudio?: () => void;
  viewStart: number;
  visibleDuration: number;
  diagnosticId: string;
};

// Only the playhead markers subscribe to playback. Reconcile track controls only when their data or viewport changes.
export const TimelineRows = memo(function TimelineRows({
  nodes, edges, events, audioTracks, issue, selectedNodeId, viewStart, visibleDuration, diagnosticId,
  onChange, onUpdateAudioClip, onSelect, onDelete, onOpenAudio,
}: TimelineRowsProps) {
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
      setClipDrag(null);
    };
    window.addEventListener('keydown', cancel, true);
    return () => window.removeEventListener('keydown', cancel, true);
  }, [draggingClip]);

  const eventByNodeId = useMemo(() => {
    const index = new Map<string, TimelineEvent>();
    for (const event of events) {
      if (!index.has(event.nodeId)) index.set(event.nodeId, event);
    }
    return index;
  }, [events]);
  const animationNodes = useMemo(() => {
    const owners = animationGroupOwners(nodes, edges);
    return nodes.filter((node) => !owners.has(node.id) && isTimelineAnimation(node.data));
  }, [nodes, edges]);
  const projectileTargets = useMemo(() => projectilePathTargets(nodes, edges), [nodes, edges]);

  const startClipDrag = (
    event: ReactPointerEvent<HTMLButtonElement>,
    kind: 'event' | 'audio',
    id: string,
    initialStart: number,
  ) => {
    if (event.button !== 0) return;
    const trackWidth = event.currentTarget.parentElement?.getBoundingClientRect().width ?? 0;
    if (!(trackWidth > 0)) return;
    event.currentTarget.setPointerCapture?.(event.pointerId);
    setClipDrag({
      kind,
      id,
      pointerId: event.pointerId,
      startClientX: event.clientX,
      initialStart,
      trackWidth,
      previewStart: initialStart,
      moved: false,
    });
  };

  const moveClipDrag = (event: ReactPointerEvent<HTMLButtonElement>) => {
    if (!clipDrag || event.pointerId !== clipDrag.pointerId) return;
    const deltaPx = event.clientX - clipDrag.startClientX;
    const moved = clipDrag.moved || Math.abs(deltaPx) > DRAG_THRESHOLD_PX;
    if (!moved) return;
    const deltaSeconds = (deltaPx / clipDrag.trackWidth) * visibleDuration;
    const previewStart = snapTimelineStart(clipDrag.initialStart + deltaSeconds, event.shiftKey);
    if (previewStart === clipDrag.previewStart && clipDrag.moved) return;
    setClipDrag({ ...clipDrag, previewStart, moved: true });
  };

  const endClipDrag = (event: ReactPointerEvent<HTMLButtonElement>, commit: boolean) => {
    if (!clipDrag || event.pointerId !== clipDrag.pointerId) return;
    if (event.currentTarget.hasPointerCapture?.(event.pointerId)) {
      event.currentTarget.releasePointerCapture(event.pointerId);
    }
    const finished = clipDrag;
    setClipDrag(null);
    if (!commit || !finished.moved || finished.previewStart === finished.initialStart) return;
    suppressClickRef.current = true;
    if (finished.kind === 'event') {
      onChange(events.map((entry) => (
        entry.id === finished.id ? { ...entry, start: finished.previewStart } : entry
      )));
    } else {
      onUpdateAudioClip?.(finished.id, { start: finished.previewStart });
    }
  };

  const handleClipClick = (action: () => void) => {
    if (suppressClickRef.current) {
      suppressClickRef.current = false;
      return;
    }
    action();
  };

  return (
    <div className="timeline-rows-scroll">
      {!animationNodes.length && (
        <div className="timeline-empty">
          <Clock3 size={15} /> Add an animation block to create your first timeline track.
        </div>
      )}
      <div className="timeline-rows">
        {(animationNodes.length > 0 || audioTracks.length > 0) && (
          <div className="timeline-playhead-overlay" aria-hidden="true">
            <div className="timeline-track"><TimelinePlayhead /></div>
          </div>
        )}
        {animationNodes.map((node) => {
          const event = eventByNodeId.get(node.id);
          const primary = Boolean(issue && (issue.eventId ? event?.id === issue.eventId : node.id === issue.nodeId));
          const affected = primary || Boolean(event && issue?.relatedEventId === event.id);
          const describeIssue = affected ? diagnosticId : undefined;
          const focusEasing = issue?.code === 'timeline.physics_easing';
          const usesAnalyticProjectile = node.data.kind === 'move_along_path' && projectileTargets.has(node.id);
          const isDraggingEvent = Boolean(event && clipDrag?.kind === 'event' && clipDrag.id === event.id && clipDrag.moved);
          const displayStart = isDraggingEvent && clipDrag ? clipDrag.previewStart : (event?.start ?? 0);

          return (
            <div
              className={`timeline-row ${selectedNodeId === node.id ? 'row-selected' : ''} ${affected ? 'row-diagnostic' : ''}`}
              key={node.id}
            >
              <button className="timeline-row-label" onClick={() => onSelect(node.id)}>
                <span className="timeline-track-dot" />
                {node.data.name}
              </button>

              <div className="timeline-track">
                {event && (
                  <button
                    className={`timeline-clip ${node.data.kind === 'wait' ? 'clip-wait' : ''}${isDraggingEvent ? ' is-dragging' : ''}`}
                    style={{
                      left: `${timelinePercent(displayStart, viewStart, visibleDuration)}%`,
                      width: `${Math.max(1.4, (event.duration / visibleDuration) * 100)}%`,
                    }}
                    onPointerDown={(pointer) => startClipDrag(pointer, 'event', event.id, event.start)}
                    onPointerMove={moveClipDrag}
                    onPointerUp={(pointer) => endClipDrag(pointer, true)}
                    onPointerCancel={(pointer) => endClipDrag(pointer, false)}
                    onClick={() => handleClipClick(() => onSelect(node.id))}
                    title={`${node.data.name}: ${displayStart.toFixed(2)}s–${(displayStart + event.duration).toFixed(2)}s (drag to move)`}
                  >
                    <span>{node.data.name}</span>
                    <small>{isDraggingEvent ? `${displayStart.toFixed(2)}s` : `${event.duration.toFixed(1)}s`}</small>
                  </button>
                )}
                {!event && (
                  <button
                    className="add-event-inline"
                    ref={primary ? setDiagnosticControl : undefined}
                    aria-describedby={describeIssue}
                    onClick={() => onChange([
                      ...events,
                      {
                        id: crypto.randomUUID(),
                        nodeId: node.id,
                        start: events.reduce((end, item) => Math.max(end, item.start + item.duration), 0),
                        duration: 1,
                        easing: 'linear',
                      },
                    ])}
                  >
                    <Plus size={12} /> Add event
                  </button>
                )}
              </div>

              {event && (
                <div className="timeline-edit">
                  <label>
                    Start{' '}
                    <input
                      ref={primary && !focusEasing ? setDiagnosticControl : undefined}
                      aria-describedby={describeIssue}
                      aria-label={`${node.data.name} start`}
                      type="number"
                      min="0"
                      step="0.1"
                      value={event.start}
                      onChange={(change) => onChange(events.map((entry) => (
                        entry.id === event.id ? { ...entry, start: Math.max(0, Number(change.target.value)) } : entry
                      )))}
                    />
                  </label>
                  <label>
                    Dur{' '}
                    <input
                      aria-label={`${node.data.name} duration`}
                      type="number"
                      min="0.1"
                      step="0.1"
                      value={event.duration}
                      onChange={(change) => onChange(events.map((entry) => (
                        entry.id === event.id ? { ...entry, duration: Math.max(0.1, Number(change.target.value)) } : entry
                      )))}
                    />
                  </label>
                  <label>
                    Ease{' '}
                    <select
                      ref={primary && focusEasing ? setDiagnosticControl : undefined}
                      aria-describedby={focusEasing ? describeIssue : undefined}
                      aria-label={`${node.data.name} easing`}
                      title={usesAnalyticProjectile
                        ? 'Projectile motion requires linear easing; choose Linear to restore a valid schedule.'
                        : 'Animation easing'}
                      value={event.easing ?? 'linear'}
                      onChange={(change) => onChange(events.map((entry) => (
                        entry.id === event.id
                          ? { ...entry, easing: change.target.value as NonNullable<TimelineEvent['easing']> }
                          : entry
                      )))}
                    >
                      {usesAnalyticProjectile && event.easing && event.easing !== 'linear' && (
                        <option value={event.easing} disabled>{event.easing.replaceAll('_', ' ')}</option>
                      )}
                      <option value="linear">Linear</option>
                      {!usesAnalyticProjectile && (
                        <>
                          <option value="smooth">Smooth</option>
                          <option value="ease_in_sine">Ease in</option>
                          <option value="ease_out_sine">Ease out</option>
                          <option value="ease_in_out_sine">Ease in/out</option>
                        </>
                      )}
                    </select>
                  </label>
                  <button className="icon-button tiny-button" title="Remove event" onClick={() => onDelete(event.id)}>
                    <X size={12} />
                  </button>
                </div>
              )}
            </div>
          );
        })}

        {audioTracks.map((clip) => {
          const isDraggingAudio = Boolean(clipDrag?.kind === 'audio' && clipDrag.id === clip.id && clipDrag.moved);
          const displayStart = isDraggingAudio && clipDrag ? clipDrag.previewStart : clip.start;
          return (
            <div className={`timeline-row audio-track-row ${clip.muted ? 'audio-muted' : ''}`} key={`audio-${clip.id}`}>
              <button
                className="timeline-row-label"
                onClick={() => onOpenAudio?.()}
                title="Open Audio Studio to edit this clip"
              >
                {clip.muted ? <VolumeX size={11} /> : <Volume2 size={11} />}
                {clip.label}
              </button>
              <div className="timeline-track">
                <button
                  className={`timeline-clip clip-audio kind-${clip.kind}${isDraggingAudio ? ' is-dragging' : ''}`}
                  style={{
                    left: `${timelinePercent(displayStart, viewStart, visibleDuration)}%`,
                    width: `${Math.max(1.4, (clip.duration / visibleDuration) * 100)}%`,
                  }}
                  onPointerDown={(pointer) => startClipDrag(pointer, 'audio', clip.id, clip.start)}
                  onPointerMove={moveClipDrag}
                  onPointerUp={(pointer) => endClipDrag(pointer, true)}
                  onPointerCancel={(pointer) => endClipDrag(pointer, false)}
                  onClick={() => handleClipClick(() => onOpenAudio?.())}
                  title={`${clip.label} (${clip.kind}): ${displayStart.toFixed(2)}s–${(displayStart + clip.duration).toFixed(2)}s (drag to move, click for Audio Studio)`}
                >
                  <span>{clip.label}</span>
                  <small>{isDraggingAudio ? `${displayStart.toFixed(2)}s` : `${clip.duration.toFixed(1)}s`}</small>
                </button>
              </div>
              <div className="timeline-audio-meta">
                <span>{clip.kind}</span>
                <span>{Math.round(clip.volume * 100)}%</span>
                {clip.captionText && <span className="timeline-cc-tag">CC</span>}
              </div>
            </div>
          );
        })}
      </div>
    </div>
  );
});
