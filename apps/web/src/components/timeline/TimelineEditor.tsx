import { useCallback, useEffect, useId, useRef, useState } from 'react';
import { AlertCircle, Clock3, Plus, Volume2, VolumeX, X } from 'lucide-react';
import { animationGroupOwners, isTimelineAnimation } from '../../connectionValidation';
import { getTimelineView, playheadPercent, timelinePercent } from '../../timeline';
import type { AudioClip, StudioEdge, StudioNode, TimelineEvent, ValidationIssue } from '../../types';

export function TimelineEditor({
  nodes,
  edges,
  events,
  audioTracks = [],
  issue,
  selectedNodeId,
  playheadTime,
  onPlayheadChange,
  onChange,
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
  onPlayheadChange: (time: number) => void;
  onChange: (events: TimelineEvent[]) => void;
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

  const { duration, visibleDuration, viewStart } = getTimelineView(totalDuration, zoomFactor, playheadTime);
  const playheadPosition = playheadPercent(playheadTime, viewStart, visibleDuration);
  const firstTick = Math.ceil(viewStart);
  const ticks = Array.from({ length: Math.floor(viewStart + visibleDuration) - firstTick + 1 }, (_, index) => firstTick + index);
  const owners = animationGroupOwners(nodes, edges);
  const animationNodes = nodes.filter((node) => !owners.has(node.id) && isTimelineAnimation(node.data));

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
        <div className="ruler-track">
          {ticks.map((tick) => (
            <span key={tick} style={{ left: `${timelinePercent(tick, viewStart, visibleDuration)}%` }}>
              {tick}<i />
            </span>
          ))}
          <i className="timeline-playhead" style={{ left: `${playheadPosition}%` }} />
        </div>
      </div>

      <div className="timeline-rows">
        {animationNodes.length ? animationNodes.map((node) => {
          const event = events.find((entry) => entry.nodeId === node.id);
          const primary = Boolean(issue && (issue.eventId ? event?.id === issue.eventId : node.id === issue.nodeId));
          const affected = primary || Boolean(event && issue?.relatedEventId === event.id);
          const describeIssue = affected ? diagnosticId : undefined;
          const focusEasing = issue?.code === 'timeline.physics_easing';
          const usesAnalyticProjectile = node.data.kind === 'move_along_path' && edges.some((edge) => (
            edge.target === node.id
            && edge.targetHandle === 'path'
            && nodes.some((source) => source.id === edge.source && source.data.componentId === 'physics.projectile_path')
          ));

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
                    className={`timeline-clip ${node.data.kind === 'wait' ? 'clip-wait' : ''}`}
                    style={{
                      left: `${timelinePercent(event.start, viewStart, visibleDuration)}%`,
                      width: `${Math.max(1.4, (event.duration / visibleDuration) * 100)}%`,
                    }}
                    onClick={() => onSelect(node.id)}
                    title={`${node.data.name}: ${event.start}s–${event.start + event.duration}s`}
                  >
                    <span>{node.data.name}</span>
                    <small>{event.duration.toFixed(1)}s</small>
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

        {audioTracks.map((clip) => (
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
                className={`timeline-clip clip-audio kind-${clip.kind}`}
                style={{
                  left: `${timelinePercent(clip.start, viewStart, visibleDuration)}%`,
                  width: `${Math.max(1.4, (clip.duration / visibleDuration) * 100)}%`,
                }}
                onClick={() => onOpenAudio?.()}
                title={`${clip.label} (${clip.kind}): ${clip.start.toFixed(1)}s–${(clip.start + clip.duration).toFixed(1)}s`}
              >
                <span>{clip.label}</span>
                <small>{clip.duration.toFixed(1)}s</small>
              </button>
            </div>
            <div className="timeline-audio-meta">
              <span>{clip.kind}</span>
              <span>{Math.round(clip.volume * 100)}%</span>
              {clip.captionText && <span className="timeline-cc-tag">CC</span>}
            </div>
          </div>
        ))}
      </div>

      <div className="timeline-foot">
        <span>
          {events.length} event{events.length === 1 ? '' : 's'}
          {audioTracks.length > 0 ? ` · ${audioTracks.length} audio` : ''}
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
            onChange={(event) => onPlayheadChange(Number(event.target.value))}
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
        <button onClick={() => { onPlayheadChange(0); onSelect(null); }}>RESET</button>
      </div>
    </div>
  );
}
