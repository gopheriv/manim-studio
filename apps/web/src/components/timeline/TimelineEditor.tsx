import { useCallback, useEffect, useId, useMemo, useRef, useState, type PointerEvent as ReactPointerEvent } from 'react';
import {
  AlertCircle,
  ChevronLeft,
  ChevronRight,
  Clock3,
  Flag,
  Pause,
  Play,
  Plus,
  Repeat,
  Volume2,
  VolumeX,
  X,
} from 'lucide-react';
import { animationGroupOwners, isTimelineAnimation } from '../../connectionValidation';
import type { StudioTransportControls } from '../../hooks/useStudioTransport';
import { getTimelineView, playheadPercent, timelinePercent } from '../../timeline';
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

export function TimelineEditor({
  nodes,
  edges,
  events,
  audioTracks = [],
  issue,
  selectedNodeId,
  playheadTime,
  transport,
  onPlayheadChange,
  onChange,
  onUpdateAudioClip,
  onSelect,
  onDelete,
  onOpenAudio,
}: {
  nodes: StudioNode[];
  edges: StudioEdge[];
  events: TimelineEvent[];
  audioTracks?: AudioClip[];
  issue?: ValidationIssue;
  selectedNodeId: string | null;
  playheadTime: number;
  transport?: StudioTransportControls;
  onPlayheadChange: (time: number) => void;
  onChange: (events: TimelineEvent[]) => void;
  onUpdateAudioClip?: (clipId: string, patch: Partial<AudioClip>) => void;
  onSelect: (id: string | null) => void;
  onDelete: (id: string) => void;
  onOpenAudio?: () => void;
}) {
  const totalDuration = Math.max(
    4,
    ...events.map((event) => event.start + event.duration),
    ...audioTracks.map((clip) => clip.start + clip.duration),
  );
  const [zoomFactor, setZoomFactor] = useState(1);
  const [clipDrag, setClipDrag] = useState<ClipDrag | null>(null);
  const suppressClickRef = useRef(false);
  const diagnosticControl = useRef<HTMLInputElement | HTMLSelectElement | HTMLButtonElement | null>(null);
  const setDiagnosticControl = useCallback((element: HTMLInputElement | HTMLSelectElement | HTMLButtonElement | null) => {
    diagnosticControl.current = element;
  }, []);
  const diagnosticId = useId();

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

  const { duration, visibleDuration, viewStart } = getTimelineView(totalDuration, zoomFactor, playheadTime);
  const playheadPosition = playheadPercent(playheadTime, viewStart, visibleDuration);
  const firstTick = Math.ceil(viewStart);
  const ticks = Array.from({ length: Math.floor(viewStart + visibleDuration) - firstTick + 1 }, (_, index) => firstTick + index);
  const eventByNodeId = useMemo(() => {
    const index = new Map<string, TimelineEvent>();
    for (const event of events) {
      if (!index.has(event.nodeId)) index.set(event.nodeId, event);
    }
    return index;
  }, [events]);
  const owners = animationGroupOwners(nodes, edges);
  const animationNodes = nodes.filter((node) => !owners.has(node.id) && isTimelineAnimation(node.data));

  const seekTo = useCallback((nextTime: number) => {
    const clamped = Math.min(duration, Math.max(0, nextTime));
    if (transport) transport.seek(clamped);
    else onPlayheadChange(clamped);
  }, [duration, onPlayheadChange, transport]);

  const seekFromRuler = (event: ReactPointerEvent<HTMLDivElement>) => {
    if (event.button !== 0) return;
    if ((event.target as Element | null)?.closest('.timeline-marker')) return;
    const rect = event.currentTarget.getBoundingClientRect();
    if (!(rect.width > 0)) return;
    const ratio = Math.min(1, Math.max(0, (event.clientX - rect.left) / rect.width));
    seekTo(Math.round((viewStart + ratio * visibleDuration) * 100) / 100);
  };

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

  const loop = transport?.state.loop;
  const hasLoopBounds = Boolean(loop && loop.out - loop.in > 1e-6);
  const markers = transport?.state.markers ?? [];

  return (
    <div className="timeline-editor">
      {issue && (
        <div className="timeline-diagnostic" id={diagnosticId}>
          <AlertCircle size={12} aria-hidden="true" />
          <span>
            {issue.message}
            {issue.start != null && issue.end != null && ` (${issue.start}–${issue.end}s)`}
            {issue.resolution && ` ${issue.resolution}`}
          </span>
        </div>
      )}

      <div className="timeline-ruler">
        <span className="timeline-row-label">TRACK</span>
        <div className="ruler-track" onPointerDown={seekFromRuler}>
          {hasLoopBounds && loop && (
            <div
              className={`timeline-loop-region ${loop.enabled ? 'enabled' : ''}`}
              style={{
                left: `${Math.max(0, timelinePercent(loop.in, viewStart, visibleDuration))}%`,
                width: `${Math.max(0.5, ((Math.min(viewStart + visibleDuration, loop.out) - Math.max(viewStart, loop.in)) / visibleDuration) * 100)}%`,
              }}
              title={`Loop ${loop.in.toFixed(2)}s–${loop.out.toFixed(2)}s${loop.enabled ? '' : ' (disabled)'}`}
            />
          )}
          {ticks.map((tick) => (
            <span key={tick} style={{ left: `${timelinePercent(tick, viewStart, visibleDuration)}%` }}>
              {tick}<i />
            </span>
          ))}
          {markers.map((marker) => (
            <button
              key={marker.id}
              type="button"
              className="timeline-marker"
              style={{ left: `${timelinePercent(marker.time, viewStart, visibleDuration)}%` }}
              aria-label={`Jump to ${marker.label} at ${marker.time.toFixed(2)}s`}
              title={`${marker.label} · ${marker.time.toFixed(2)}s (click to seek, right-click to remove)`}
              onClick={(event) => {
                event.stopPropagation();
                seekTo(marker.time);
              }}
              onContextMenu={(event) => {
                event.preventDefault();
                event.stopPropagation();
                transport?.removeMarker(marker.id);
              }}
            />
          ))}
          <i className="timeline-playhead" style={{ left: `${playheadPosition}%` }} />
        </div>
      </div>

      <div className="timeline-rows">
        {animationNodes.length ? animationNodes.map((node) => {
          const event = eventByNodeId.get(node.id);
          const primary = Boolean(issue && (issue.eventId ? event?.id === issue.eventId : node.id === issue.nodeId));
          const affected = primary || Boolean(event && issue?.relatedEventId === event.id);
          const describeIssue = affected ? diagnosticId : undefined;
          const focusEasing = issue?.code === 'timeline.physics_easing';
          const usesAnalyticProjectile = node.data.kind === 'move_along_path' && edges.some((edge) => (
            edge.target === node.id
            && edge.targetHandle === 'path'
            && nodes.some((source) => source.id === edge.source && source.data.componentId === 'physics.projectile_path')
          ));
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
                <i className="timeline-playhead" style={{ left: `${playheadPosition}%` }} />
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
        }) : (
          <div className="timeline-empty">
            <Clock3 size={15} /> Add an animation block to create your first timeline track.
          </div>
        )}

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
                <i className="timeline-playhead" style={{ left: `${playheadPosition}%` }} />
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

      <div className="timeline-foot">
        {transport && (
          <div className="timeline-transport" role="group" aria-label="Playback transport">
            <button
              type="button"
              className="transport-btn"
              aria-label="Step back one frame"
              title="Step back 1 frame (← · Shift+← for 10)"
              onClick={() => transport.stepFrames(-1)}
            >
              <ChevronLeft size={12} />
            </button>
            <button
              type="button"
              className={`transport-btn transport-play${transport.state.playing ? ' active' : ''}`}
              aria-label={transport.state.playing ? 'Pause playback' : 'Play timeline'}
              title={transport.state.playing ? 'Pause (Space)' : 'Play (Space)'}
              onClick={transport.toggle}
            >
              {transport.state.playing ? <Pause size={11} /> : <Play size={11} />}
            </button>
            <button
              type="button"
              className="transport-btn"
              aria-label="Step forward one frame"
              title="Step forward 1 frame (→ · Shift+→ for 10)"
              onClick={() => transport.stepFrames(1)}
            >
              <ChevronRight size={12} />
            </button>
            <span className="transport-sep" aria-hidden="true" />
            <button
              type="button"
              className={`transport-btn${hasLoopBounds ? ' has-bound' : ''}`}
              aria-label="Set loop in"
              title="Set loop in at playhead (I)"
              onClick={() => transport.setLoopIn()}
            >
              I
            </button>
            <button
              type="button"
              className={`transport-btn${loop?.enabled ? ' active' : ''}`}
              aria-label="Toggle loop"
              aria-pressed={Boolean(loop?.enabled)}
              title={hasLoopBounds && loop
                ? `Loop ${loop.in.toFixed(1)}s–${loop.out.toFixed(1)}s (click to toggle)`
                : 'Loop playback'}
              onClick={() => transport.setLoopEnabled(!loop?.enabled)}
            >
              <Repeat size={11} />
            </button>
            <button
              type="button"
              className={`transport-btn${hasLoopBounds ? ' has-bound' : ''}`}
              aria-label="Set loop out"
              title="Set loop out at playhead (O)"
              onClick={() => transport.setLoopOut()}
            >
              O
            </button>
            {hasLoopBounds && (
              <button
                type="button"
                className="transport-btn"
                aria-label="Clear loop"
                title="Clear loop region"
                onClick={transport.clearLoop}
              >
                <X size={10} />
              </button>
            )}
            <span className="transport-sep" aria-hidden="true" />
            <button
              type="button"
              className="transport-btn"
              aria-label="Add narration marker"
              title="Add marker at playhead (M)"
              onClick={() => transport.addMarker()}
            >
              <Flag size={11} />
            </button>
            <select
              className="transport-rate"
              aria-label="Playback rate"
              value={String(transport.state.playbackRate)}
              onChange={(event) => transport.setPlaybackRate(Number(event.target.value))}
            >
              <option value="0.5">0.5×</option>
              <option value="1">1×</option>
              <option value="1.5">1.5×</option>
              <option value="2">2×</option>
            </select>
          </div>
        )}
        <span>
          {events.length} event{events.length === 1 ? '' : 's'}
          {audioTracks.length > 0 ? ` · ${audioTracks.length} audio` : ''}
          {markers.length > 0 ? ` · ${markers.length} marker${markers.length === 1 ? '' : 's'}` : ''}
          {' · '}0–{duration.toFixed(1)}s
        </span>
        <label className="timeline-playhead-control">
          <span>{playheadTime.toFixed(2)}s</span>
          <input
            aria-label="Timeline playhead"
            type="range"
            min="0"
            max={duration}
            step="0.01"
            value={Math.min(playheadTime, duration)}
            onChange={(event) => seekTo(Number(event.target.value))}
          />
        </label>
        <label className="timeline-zoom-control">
          <span>Zoom</span>
          <input
            aria-label="Timeline zoom"
            type="range"
            min="1"
            max="4"
            step="0.25"
            value={zoomFactor}
            onChange={(event) => setZoomFactor(Number(event.target.value))}
          />
        </label>
        <button onClick={() => { seekTo(0); onSelect(null); }}>RESET</button>
      </div>
    </div>
  );
}
