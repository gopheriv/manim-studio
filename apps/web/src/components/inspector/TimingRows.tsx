import { ChevronLeft, ChevronRight } from 'lucide-react';
import { ease } from '../../live/scene';
import { neighbourWord, wordStartingAt, type SpokenWord } from '../../live/words';
import { EASINGS, type EventPatch } from '../../timeline';
import type { TimelineEvent } from '../../types';
import { TimeCell } from '../timeline/TimeCell';

const curve = (easing: TimelineEvent['easing']) =>
  `M2 18${Array.from({ length: 16 }, (_, index) => (index + 1) / 16).map((u) => `L${(2 + 20 * u).toFixed(1)} ${(18 - 16 * ease(easing, u)).toFixed(1)}`).join('')}`;

/** When an animation runs: in seconds, by spoken word, and how it speeds up and slows down. */
export function TimingRows({ event, words, linearOnly, onChange }: {
  event: TimelineEvent; words: SpokenWord[]; linearOnly: boolean; onChange: (patch: EventPatch, mergeKey?: string) => void;
}) {
  const word = wordStartingAt(words, event.start);
  const back = neighbourWord(words, event.start, -1);
  const next = neighbourWord(words, event.start, 1);
  const easing = event.easing ?? 'linear';
  return (
    <div className="rows">
      <label className="row"><span className="port-name">Start</span>
        <span className="box"><TimeCell className="mono" label="Start" value={event.start} min={0} onValue={(start) => onChange({ start }, 'start')} /><span className="dim">s</span></span></label>
      <label className="row"><span className="port-name">Duration</span>
        <span className="box"><TimeCell className="mono" label="Duration" value={event.duration} min={0.1} onValue={(duration) => onChange({ duration }, 'duration')} /><span className="dim">s</span></span></label>
      {words.length > 0 && <div className="row" role="group" aria-label="On word"><span className="port-name">On word</span>
        <span className="stepper">
          <button type="button" className="icon mini" aria-label="Previous word" title="Previous word" disabled={!back} onClick={() => { if (back) onChange({ start: back.start }, 'word'); }}><ChevronLeft size={14} /></button>
          <span className={word ? 'math' : 'dim'} aria-live="polite">{word ? `“${word.text}”` : 'Between words'}</span>
          <button type="button" className="icon mini" aria-label="Next word" title="Next word" disabled={!next} onClick={() => { if (next) onChange({ start: next.start }, 'word'); }}><ChevronRight size={14} /></button>
        </span></div>}
      <div className="row"><span className="port-name">Easing</span>
        <span className="eases" role="group" aria-label="Easing">
          {EASINGS.map(([id, label]) => {
            const blocked = linearOnly && id !== 'linear';
            return <button key={id} type="button" className={`ease${easing === id ? ' on' : ''}`} aria-label={label} aria-pressed={easing === id} disabled={blocked}
              title={blocked ? 'Projectile motion requires linear easing' : label} onClick={() => onChange({ easing: id })}>
              <svg viewBox="0 0 24 20" width="20" height="17" aria-hidden="true" fill="none" stroke="currentColor" strokeWidth="1.5"><path d={curve(id)} /></svg></button>;
          })}
        </span></div>
    </div>
  );
}
