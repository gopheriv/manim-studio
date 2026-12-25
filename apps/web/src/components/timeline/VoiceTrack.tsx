import { useEffect, useMemo, useReducer, type CSSProperties } from 'react';
import type { VoiceLine } from '../../live/useVoice';
import { useLiveText } from '../../live/LiveContext';
import type { SnapTarget, SpokenWord } from '../../live/words';
import { timelinePercent } from '../../timeline';

/** Loudness as a shape mirrored around the middle, in a box as wide as there are samples and 32 high. */
export function waveShape(peaks: readonly number[]): string {
  const loudest = Math.max(...peaks, 0.001);
  const half = peaks.map((peak) => Math.max(0.6, (peak / loudest) * 14));
  return `M0 ${(16 - half[0]).toFixed(1)}${half.map((h, index) => `L${index + 0.5} ${(16 - h).toFixed(1)}`).join('')}${half.map((h, index) => [index, h] as const).reverse().map(([index, h]) => `L${index + 0.5} ${(16 + h).toFixed(1)}`).join('')}Z`;
}

function Wave({ line, viewStart, visibleDuration }: { line: VoiceLine; viewStart: number; visibleDuration: number }) {
  const { clip, peaks } = line;
  const path = useMemo(() => peaks?.length ? waveShape(peaks) : null, [peaks]);
  const played = useLiveText((time) => (Math.min(1, Math.max(0, (time - clip.start) / clip.duration)) * 100).toFixed(1));
  const box = { left: `${timelinePercent(clip.start, viewStart, visibleDuration)}%`, width: `${(clip.duration / visibleDuration) * 100}%` };
  if (!path || !peaks) return <span className="wave-flat" style={box} />;
  const view = `0 0 ${peaks.length} 32`;
  return <>
    <svg className="wave" viewBox={view} preserveAspectRatio="none" aria-hidden="true" style={box}><path d={path} /></svg>
    <svg className="wave lit" viewBox={view} preserveAspectRatio="none" aria-hidden="true" style={{ ...box, clipPath: `inset(0 ${100 - Number(played)}% 0 0)` }}><path d={path} /></svg>
  </>;
}

const widths = new Map<string, number>();
let pen: CanvasRenderingContext2D | null | undefined;

/** Width of a word in the 12 px interface font. */
function textWidth(text: string): number {
  const known = widths.get(text);
  if (known !== undefined) return known;
  if (pen === undefined) {
    pen = document.createElement('canvas').getContext('2d');
    if (pen) pen.font = `12px ${getComputedStyle(document.body).fontFamily}`;
  }
  const width = pen ? pen.measureText(text).width : text.length * 6.5;
  // Until the interface font has loaded, this is the width in the fallback font.
  if (!pen || !document.fonts || document.fonts.check(pen.font, text)) widths.set(text, width);
  return width;
}

/** The narration: its loudness, and its words where the voice is estimated to say them. */
export function VoiceTrack({ lines, words, snap, viewStart, visibleDuration, trackWidth, onSeek, onOpenAudio }: {
  lines: VoiceLine[]; words: SpokenWord[]; snap: SnapTarget | null; viewStart: number; visibleDuration: number; trackWidth: number;
  onSeek: (time: number) => void; onOpenAudio?: () => void;
}) {
  const [, measureAgain] = useReducer((count: number) => count + 1, 0);
  useEffect(() => {
    document.fonts?.addEventListener('loadingdone', measureAgain);
    return () => document.fonts?.removeEventListener('loadingdone', measureAgain);
  }, []);
  const now = useLiveText((time) => String(words.findIndex((word) => time >= word.start && time < word.end)));
  if (!lines.length) return <div className="voice is-empty"><button type="button" className="link" onClick={onOpenAudio}>Add narration</button></div>;
  return (
    <div className="voice">
      {lines.map((line) => <Wave key={line.clip.id} line={line} viewStart={viewStart} visibleDuration={visibleDuration} />)}
      {words.map((word, index) => {
        const spoken = String(index) === now;
        const width = Math.max(0.03, word.end - word.start + 0.03);
        // Up to the next word, so that two labels never touch.
        const room = Math.min(width, (words[index + 1]?.start ?? Infinity) - word.start);
        const fits = (room / visibleDuration) * trackWidth > textWidth(word.text) + 4;
        const caught = Boolean(snap?.word) && snap?.time === word.start;
        return <button key={`${word.clipId}-${index}`} type="button" className={`word${spoken ? ' on' : ''}${caught ? ' caught' : ''}`} aria-label={`Go to “${word.text}”`}
          style={{ left: `${timelinePercent(word.start, viewStart, visibleDuration)}%`, width: `${(width / visibleDuration) * 100}%` } as CSSProperties}
          onClick={() => onSeek(word.start)}>{fits || spoken || caught ? word.text : ''}</button>;
      })}
    </div>
  );
}
