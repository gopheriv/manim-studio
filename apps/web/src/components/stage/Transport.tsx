import { useRef, type PointerEvent as ReactPointerEvent } from 'react';
import { Pause, Play, Repeat, SkipBack } from 'lucide-react';
import { usePlayheadTime } from '../../hooks/usePlayheadTime';
import type { StudioTransportControls } from '../../hooks/useStudioTransport';
import { formatValue } from '../../live/expression';
import { useLive, useLiveText } from '../../live/LiveContext';
import { wordAt, type SpokenWord } from '../../live/words';

const PIXELS_PER_FRAME = 4;

/** One turn is two seconds of video. Dragging or the arrow keys step through single frames. */
function JogWheel({ transport, end }: { transport: StudioTransportControls; end: number }) {
  const time = usePlayheadTime(transport.clock);
  const rate = Math.max(1, transport.state.frameRate);
  const from = useRef<{ pointerId: number; x: number; frame: number } | null>(null);
  const frame = Math.round(time * rate);
  const stop = (event: ReactPointerEvent<HTMLDivElement>) => { if (from.current?.pointerId === event.pointerId) from.current = null; };
  return (
    <div className="jog" role="slider" tabIndex={0} aria-label="Frame" title="Drag to step through frames" aria-valuemin={0} aria-valuemax={Math.round(end * rate)} aria-valuenow={frame}
      onPointerDown={(event) => {
        if (event.button !== 0) return;
        event.currentTarget.setPointerCapture(event.pointerId);
        transport.pause();
        from.current = { pointerId: event.pointerId, x: event.clientX, frame };
      }}
      onPointerMove={(event) => {
        const start = from.current;
        if (start?.pointerId !== event.pointerId) return;
        const next = Math.max(0, start.frame + Math.round((event.clientX - start.x) / PIXELS_PER_FRAME));
        if (next !== frame) transport.seek(next / rate);
      }}
      onPointerUp={stop} onLostPointerCapture={stop}
      onKeyDown={(event) => {
        const by = { ArrowLeft: -1, ArrowDown: -1, ArrowRight: 1, ArrowUp: 1 }[event.key];
        if (!by) return;
        event.preventDefault();
        event.stopPropagation();
        transport.stepFrames(by * (event.shiftKey ? 10 : 1));
      }}>
      <svg viewBox="0 0 36 36" width="36" height="36" aria-hidden="true" style={{ transform: `rotate(${(time * 180).toFixed(1)}deg)` }}>
        <circle cx="18" cy="18" r="16.5" /><circle cx="18" cy="18" r="11" />
        <path d="M18 2v5M29.3 6.7l-3.5 3.5M34 18h-5M29.3 29.3l-3.5 -3.5M18 34v-5M6.7 29.3l3.5 -3.5M2 18h5M6.7 6.7l3.5 3.5" /><path className="notch" d="M18 8v6" />
      </svg>
    </div>
  );
}

function Clock({ transport, end }: { transport: StudioTransportControls; end: number }) {
  const time = usePlayheadTime(transport.clock);
  return <span className="clock"><span className="mono big">{time.toFixed(2)}</span><span className="mono dim">/ {end.toFixed(2)} s</span>
    <span className="mono dim fr">Frame {Math.round(time * transport.state.frameRate)}</span></span>;
}

/** Play, loop, the jog wheel and the clock, under the stage. */
export function Transport({ transport, words }: { transport: StudioTransportControls; words: SpokenWord[] }) {
  const live = useLive();
  const { playing, loop, duration } = transport.state;
  const end = live?.duration || duration;
  const atStart = useLiveText((time) => time <= 0 ? 'start' : '') === 'start';
  const spoken = useLiveText((time) => wordAt(words, time)?.text ?? '');
  const held = live ? live.scene.trackers.filter((tracker) => tracker.id in live.held).map((tracker) => `${tracker.symbol} held at ${formatValue(live.held[tracker.id])}`) : [];
  return (
    <div className={`transport${playing ? ' playing' : ''}`} role="group" aria-label="Playback">
      <button type="button" className="icon" aria-label="Go to start" title="Go to start (Home)" disabled={atStart} onClick={() => transport.seek(0)}><SkipBack size={16} /></button>
      <button type="button" className="play" aria-label={playing ? 'Pause playback' : 'Play timeline'} title={playing ? 'Pause (Space)' : 'Play (Space)'} onClick={transport.toggle}>
        {playing ? <Pause size={16} fill="currentColor" /> : <Play size={16} fill="currentColor" />}
      </button>
      <button type="button" className={`icon${loop.enabled ? ' on' : ''}`} aria-label="Loop" title="Loop" aria-pressed={loop.enabled} onClick={() => transport.setLoopEnabled(!loop.enabled)}><Repeat size={16} /></button>
      <JogWheel transport={transport} end={end} />
      <Clock transport={transport} end={end} />
      <span className="grow" />
      {held.length > 0 && <span className="held-tag" role="status"><span className="math">{held.join(', ')}</span>
        <button type="button" className="link" onClick={live?.release}>Release</button></span>}
      <span className="spoken math" aria-hidden="true">{held.length ? '' : spoken}</span>
    </div>
  );
}
