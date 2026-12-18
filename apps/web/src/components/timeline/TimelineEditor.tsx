import { useCallback, useId, useMemo, useState, type PointerEvent as ReactPointerEvent } from 'react';
import {
  AlertCircle,
  ChevronLeft,
  ChevronRight,
  Flag,
  Pause,
  Play,
  Repeat,
  X,
} from 'lucide-react';
import { PlayheadPosition, TimelinePlayhead } from './TimelinePlayhead';
import { TimelineRows } from './TimelineRows';
import { usePlayheadTime } from '../../hooks/usePlayheadTime';
import type { StudioTransportControls } from '../../hooks/useStudioTransport';
import { getTimelineView, playheadPercent, timelinePercent } from '../../timeline';
import type { AudioClip, StudioEdge, StudioNode, TimelineEvent, ValidationIssue } from '../../types';

const EMPTY_AUDIO_TRACKS: AudioClip[] = [];

export function TimelineEditor({
  nodes,
  edges,
  events,
  audioTracks = EMPTY_AUDIO_TRACKS,
  issue,
  selectedNodeId,
  transport,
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
  transport: StudioTransportControls;
  onChange: (events: TimelineEvent[]) => void;
  onUpdateAudioClip?: (clipId: string, patch: Partial<AudioClip>) => void;
  onSelect: (id: string | null) => void;
  onDelete: (id: string) => void;
  onOpenAudio?: () => void;
}) {
  const playheadTime = usePlayheadTime(transport.clock);
  const totalDuration = useMemo(() => {
    let end = 4;
    for (const event of events) end = Math.max(end, event.start + event.duration);
    for (const clip of audioTracks) end = Math.max(end, clip.start + clip.duration);
    return end;
  }, [events, audioTracks]);
  const [zoomFactor, setZoomFactor] = useState(1);
  const diagnosticId = useId();

  const { duration, visibleDuration, viewStart } = getTimelineView(totalDuration, zoomFactor, playheadTime);
  const playheadPosition = playheadPercent(playheadTime, viewStart, visibleDuration);
  const firstTick = Math.ceil(viewStart);
  const ticks = Array.from({ length: Math.floor(viewStart + visibleDuration) - firstTick + 1 }, (_, index) => firstTick + index);
  const seekTo = useCallback((nextTime: number) => {
    const clamped = Math.min(duration, Math.max(0, nextTime));
    transport.seek(clamped);
  }, [duration, transport]);

  const seekFromRuler = (event: ReactPointerEvent<HTMLDivElement>) => {
    if (event.button !== 0) return;
    if ((event.target as Element | null)?.closest('.timeline-marker')) return;
    const rect = event.currentTarget.getBoundingClientRect();
    if (!(rect.width > 0)) return;
    const ratio = Math.min(1, Math.max(0, (event.clientX - rect.left) / rect.width));
    seekTo(Math.round((viewStart + ratio * visibleDuration) * 100) / 100);
  };

  const loop = transport.state.loop;
  const hasLoopBounds = Boolean(loop && loop.out - loop.in > 1e-6);
  const markers = transport.state.markers;

  return (
    <div className="timeline-editor">
      <PlayheadPosition.Provider value={playheadPosition}>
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
                  transport.removeMarker(marker.id);
                }}
              />
            ))}
            <TimelinePlayhead />
          </div>
        </div>

        <TimelineRows
          nodes={nodes} edges={edges} events={events} audioTracks={audioTracks} issue={issue}
          selectedNodeId={selectedNodeId} viewStart={viewStart} visibleDuration={visibleDuration} diagnosticId={diagnosticId}
          onChange={onChange} onUpdateAudioClip={onUpdateAudioClip} onSelect={onSelect} onDelete={onDelete} onOpenAudio={onOpenAudio}
        />
      </PlayheadPosition.Provider>

      <div className="timeline-foot">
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
