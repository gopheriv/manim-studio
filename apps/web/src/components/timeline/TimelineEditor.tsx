import { useCallback, useEffect, useId, useMemo, useRef, useState, useSyncExternalStore, type CSSProperties, type PointerEvent as ReactPointerEvent } from 'react';
import { AlertCircle, Clapperboard, Flag, X } from 'lucide-react';
import { chapterRibbon } from '../../chapters';
import { partText, SHORTEST_PART } from '../../renderPart';
import { usePlayheadTime } from '../../hooks/usePlayheadTime';
import type { StudioTransportControls } from '../../hooks/useStudioTransport';
import { useLivePart, useLiveText } from '../../live/LiveContext';
import type { Voice } from '../../live/useVoice';
import type { SnapTarget } from '../../live/words';
import { getTimelineView, timelineExtent, timelinePercent, timelineTicks } from '../../timeline';
import type { AudioClip, Chapter, StudioEdge, StudioNode, TimelineEvent, TimeRange, ValidationIssue } from '../../types';
import { TimelineRows } from './TimelineRows';
import { VoiceTrack } from './VoiceTrack';

const NO_AUDIO: AudioClip[] = [];
const NO_VOICE: Voice = { lines: [], words: [] };

/** Loop, marker, rate and zoom controls, in the dock's header. */
export function TimelineTools({ transport, zoom, renderBlocked, onRenderPart, onZoom }: {
  transport: StudioTransportControls; zoom: number; renderBlocked: boolean; onRenderPart: (part: TimeRange) => void; onZoom: (zoom: number) => void;
}) {
  const { loop, playbackRate } = transport.state;
  const bounded = loop.out - loop.in > 1e-6;
  return (
    <div className="tl-tools" role="group" aria-label="Loop, markers and zoom">
      <button type="button" className="icon mini mono" aria-label="Set loop in" title="Loop from the time cursor (I)" onClick={() => transport.setLoopIn()}>I</button>
      <button type="button" className="icon mini mono" aria-label="Set loop out" title="Loop to the time cursor (O)" onClick={() => transport.setLoopOut()}>O</button>
      {bounded && <button type="button" className="icon mini" aria-label="Clear loop" title="Clear the loop range" onClick={transport.clearLoop}><X size={12} /></button>}
      {bounded && <button type="button" className="btn slim" aria-label="Render loop range" title={`Render only ${partText({ start: loop.in, end: loop.out })}`}
        disabled={renderBlocked || loop.out - loop.in < SHORTEST_PART} onClick={() => onRenderPart({ start: loop.in, end: loop.out })}><Clapperboard size={13} aria-hidden="true" /><span className="slim-label">Render range</span></button>}
      <button type="button" className="icon mini" aria-label="Add marker" title="Add a marker at the time cursor (M)" onClick={() => transport.addMarker()}><Flag size={12} /></button>
      <select className="slim-select mono" aria-label="Playback rate" title="Playback rate" value={String(playbackRate)} onChange={(event) => transport.setPlaybackRate(Number(event.target.value))}>
        {['0.5', '1', '1.5', '2'].map((rate) => <option key={rate} value={rate}>{rate}×</option>)}
      </select>
      <label className="zoom-field"><span className="slim-label">Zoom</span>
        <input aria-label="Timeline zoom" className="range" type="range" min="1" max="4" step="0.25" value={zoom} onChange={(event) => onZoom(Number(event.target.value))} /></label>
    </div>
  );
}

function Cursor({ viewStart, visibleDuration, onScrub }: { viewStart: number; visibleDuration: number; onScrub: (event: ReactPointerEvent<HTMLElement>) => void }) {
  const held = useLivePart((live) => Boolean(live?.isHeld));
  const left = useLiveText((time) => timelinePercent(time, viewStart, visibleDuration).toFixed(3));
  const at = Number(left);
  return at < -0.01 || at > 100.01 ? null : <div className={`cursor${held ? ' held' : ''}`} style={{ left: `${left}%` }} onPointerDown={onScrub} />;
}

/** Keyboard and assistive control of the time cursor. The pointer uses the scale it lies on. */
function Playhead({ transport }: { transport: StudioTransportControls }) {
  const time = usePlayheadTime(transport.clock);
  const { duration } = transport.state;
  return <input className="playhead-range" aria-label="Timeline playhead" type="range" min="0" max={duration} step="0.01" value={Math.min(time, duration)}
    aria-valuetext={`${time.toFixed(2)} seconds`} onChange={(event) => transport.seek(Number(event.target.value))} />;
}

export function TimelineEditor({
  nodes, edges, events, chapters, audioTracks = NO_AUDIO, voice = NO_VOICE, issue, selectedNodeId, transport, zoom, tracks, magnet,
  onChange, onUpdateAudioClip, onSelect, onDelete, onOpenAudio, onSnapped,
}: {
  nodes: StudioNode[];
  edges: StudioEdge[];
  events: TimelineEvent[];
  chapters: Chapter[];
  audioTracks?: AudioClip[];
  voice?: Voice;
  issue?: ValidationIssue;
  selectedNodeId: string | null;
  transport: StudioTransportControls;
  zoom: number;
  tracks: boolean;
  magnet: boolean;
  onChange: (events: TimelineEvent[], mergeKey?: string) => void;
  onUpdateAudioClip?: (clipId: string, patch: Partial<AudioClip>) => void;
  onSelect: (id: string | null) => void;
  onDelete: (id: string) => void;
  onOpenAudio?: () => void;
  onSnapped: (text: string) => void;
}) {
  const diagnosticId = useId();
  const scale = useRef<HTMLDivElement>(null);
  const [trackWidth, setTrackWidth] = useState(700);
  const [snap, setSnap] = useState<SnapTarget | null>(null);
  useEffect(() => {
    const element = scale.current;
    if (!element || typeof ResizeObserver === 'undefined') return;
    const observer = new ResizeObserver(([entry]) => { if (entry.contentRect.width > 0) setTrackWidth(entry.contentRect.width); });
    observer.observe(element);
    return () => observer.disconnect();
  }, []);

  const extent = useMemo(() => {
    let end = 0;
    for (const event of events) end = Math.max(end, event.start + event.duration);
    for (const clip of audioTracks) end = Math.max(end, clip.start + clip.duration);
    return timelineExtent(end);
  }, [events, audioTracks]);
  // While the pointer scrubs a zoomed timeline the visible part stands still, or the scale would run from under it.
  const [frozen, setFrozen] = useState<number | null>(null);
  const following = useSyncExternalStore(transport.clock.subscribeTime, () => getTimelineView(extent, zoom, transport.clock.getTime()).viewStart);
  const { visibleDuration } = getTimelineView(extent, zoom, 0);
  const viewStart = frozen ?? following;

  const { seek } = transport;
  const scrub = useCallback((event: ReactPointerEvent<HTMLElement>) => {
    const box = scale.current?.getBoundingClientRect();
    if (event.button !== 0 || !box || !(box.width > 0) || (event.target as Element).closest('.timeline-marker')) return;
    event.preventDefault();
    const at = (x: number) => seek(Math.max(0, Math.round((viewStart + ((x - box.left) / box.width) * visibleDuration) * 100) / 100));
    const move = (next: PointerEvent) => { if (next.pointerId === event.pointerId) at(next.clientX); };
    const stop = (next: PointerEvent) => {
      if (next.pointerId !== event.pointerId) return;
      window.removeEventListener('pointermove', move);
      window.removeEventListener('pointerup', stop);
      window.removeEventListener('pointercancel', stop);
      setFrozen(null);
    };
    setFrozen(viewStart);
    window.addEventListener('pointermove', move);
    window.addEventListener('pointerup', stop);
    window.addEventListener('pointercancel', stop);
    at(event.clientX);
  }, [seek, viewStart, visibleDuration]);

  const ribbon = useMemo(() => chapterRibbon(chapters, events), [chapters, events]);
  const current = useLiveText((time) => ribbon.find((part) => time >= part.start && time < part.end)?.chapter.id ?? '');
  const pct = (time: number) => `${timelinePercent(time, viewStart, visibleDuration)}%`;
  const ticks = timelineTicks(viewStart, visibleDuration, trackWidth);
  const { loop, markers } = transport.state;
  const spoken = voice.lines.length > 0;

  return (
    <div className="tl">
      {issue && <div className="timeline-diagnostic" id={diagnosticId}><AlertCircle size={12} aria-hidden="true" />
        <span>{issue.message}{issue.start != null && issue.end != null && ` (${issue.start}–${issue.end}s)`}{issue.resolution && ` ${issue.resolution}`}</span></div>}
      <div className="tl-body">
        <div className="tl-fixed">
          <div className="l-chap dim">Chapters</div>
          <div className="ribbon">
            {ribbon.map((part) => (
              <button key={part.chapter.id} type="button" className={`chap${current === part.chapter.id ? ' on' : ''}`} aria-label={`Go to chapter ${part.chapter.name}`} title={part.chapter.name}
                style={{ left: pct(part.start), width: `${((part.end - part.start) / visibleDuration) * 100}%`, '--tint': part.chapter.color } as CSSProperties} onClick={() => transport.seek(part.start)}>
                <span className="ch-num">{part.number}</span>{((part.end - part.start) / visibleDuration) * trackWidth > 84 && <span className="math cut">{part.chapter.name}</span>}
              </button>
            ))}
            {!ribbon.length && <span className="dim ribbon-hint">Select blocks in the graph and choose New chapter</span>}
          </div>
          <div className="tl-cols"><span>Object</span><span className="r">Start</span><span className="r">Duration</span></div>
          <div className="scale" ref={scale} onPointerDown={scrub}>
            <Playhead transport={transport} />
            {loop.out - loop.in > 1e-6 && <span className={`loop-range${loop.enabled ? ' on' : ''}`} title={`Loop ${loop.in.toFixed(2)}–${loop.out.toFixed(2)} s${loop.enabled ? '' : ' (off)'}`}
              style={{ left: pct(loop.in), width: `${((loop.out - loop.in) / visibleDuration) * 100}%` }} />}
            <span className="fine" style={{ backgroundSize: `${10 / visibleDuration}% 100%`, backgroundPositionX: `${-((viewStart * 10) % 1) * (10 / visibleDuration)}%` }} />
            {ticks.map(({ time, label }) => <span key={time} className="tick" style={{ left: pct(time) }}>{label}</span>)}
            {markers.map((marker) => (
              <button key={marker.id} type="button" className="timeline-marker" style={{ left: pct(marker.time) }} aria-label={`Go to ${marker.label} at ${marker.time.toFixed(2)} s`}
                title={`${marker.label} · ${marker.time.toFixed(2)} s. Press Delete or right-click to remove`} onClick={() => transport.seek(marker.time)}
                onKeyDown={(event) => { if (event.key === 'Delete') { event.stopPropagation(); transport.removeMarker(marker.id); } }}
                onContextMenu={(event) => { event.preventDefault(); transport.removeMarker(marker.id); }} />
            ))}
          </div>
          <div className="l-voice"><span>Voice</span><span className="dim cut" title={spoken ? 'The voice file has no word times, so they are worked out from its captions and loudness' : undefined}>
            {!spoken ? 'No narration' : voice.words.length ? 'Word times are estimated' : 'No captions'}</span></div>
          <VoiceTrack lines={voice.lines} words={voice.words} snap={snap} viewStart={viewStart} visibleDuration={visibleDuration} trackWidth={trackWidth} onSeek={transport.seek} onOpenAudio={onOpenAudio} />
        </div>
        {tracks && <div className="lanes" style={{ '--second-width': `${trackWidth / visibleDuration}px`, '--shift': `${-(viewStart % 1) * (trackWidth / visibleDuration)}px` } as CSSProperties}>
          <TimelineRows
            nodes={nodes} edges={edges} events={events} audioTracks={audioTracks} words={voice.words} magnet={magnet} issue={issue} selectedNodeId={selectedNodeId}
            viewStart={viewStart} visibleDuration={visibleDuration} trackWidth={trackWidth} diagnosticId={diagnosticId}
            onChange={onChange} onUpdateAudioClip={onUpdateAudioClip} onSelect={onSelect} onDelete={onDelete} onOpenAudio={onOpenAudio} onSnap={setSnap} onSnapped={onSnapped} />
        </div>}
        <div className="tl-over">
          {snap && <span className="snap-line" style={{ left: pct(snap.time) }} />}
          <Cursor viewStart={viewStart} visibleDuration={visibleDuration} onScrub={scrub} />
        </div>
      </div>
    </div>
  );
}
