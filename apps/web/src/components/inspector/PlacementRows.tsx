import { useId, useState } from 'react';
import { PIVOTS } from '../../placement';
import type { Placement2D } from '../../types';

const PIVOT_NAMES: Record<(typeof PIVOTS)[number], string> = {
  center: 'Center', left: 'Left', right: 'Right', top: 'Top', bottom: 'Bottom',
  top_left: 'Top left', top_right: 'Top right', bottom_left: 'Bottom left', bottom_right: 'Bottom right',
};

/** Saved when the field is left or Enter is pressed. An empty field means that the block decides itself. */
function Cell({ label, value, unit, min, max, step, onCommit }: {
  label: string; value: number | null; unit?: string; min: number; max: number; step: number; onCommit: (value: number | null) => void;
}) {
  const [draft, setDraft] = useState<string | null>(null);
  const commit = () => {
    if (draft === null) return;
    setDraft(null);
    const next = draft.trim() === '' ? null : Number(draft);
    if (next === value || (next !== null && !Number.isFinite(next))) return;
    onCommit(next === null ? null : Math.min(max, Math.max(min, next)));
  };
  return <span className="box"><input type="number" aria-label={label} min={min} max={max} step={step} placeholder="Auto" value={draft ?? value ?? ''}
    onChange={(event) => setDraft(event.target.value)} onBlur={commit}
    onKeyDown={(event) => { if (event.key === 'Enter') commit(); if (event.key === 'Escape') setDraft(null); }} />
    {unit && <span className="dim">{unit}</span>}</span>;
}

/** Position, angle and size of the whole block, on top of its own parameters. */
export function PlacementRows({ value = {}, onChange }: { value?: Placement2D; onChange: (value: Placement2D | null) => void }) {
  const pivot = useId();
  const [x, y] = value.position ?? [null, null];
  const move = (next: [number | null, number | null]) => onChange({ ...value, position: next[0] === null && next[1] === null ? null : [next[0] ?? 0, next[1] ?? 0] });
  return <div className="rows">
    <div className="parameter-field"><span className="port-name">Position</span>
      <span className="pair"><Cell label="Position x" value={x} unit="x" min={-100} max={100} step={0.1} onCommit={(next) => move([next, y])} />
        <Cell label="Position y" value={y} unit="y" min={-100} max={100} step={0.1} onCommit={(next) => move([x, next])} /></span></div>
    <div className="parameter-field"><span className="port-name">Angle</span>
      <Cell label="Angle" value={value.rotation ?? 0} unit="°" min={-3600} max={3600} step={5} onCommit={(rotation) => onChange({ ...value, rotation: rotation ?? 0 })} /></div>
    <div className="parameter-field"><span className="port-name">Scale</span>
      <Cell label="Scale" value={value.scale ?? 1} unit="×" min={0.01} max={100} step={0.1} onCommit={(scale) => onChange({ ...value, scale: scale ?? 1 })} /></div>
    <div className="parameter-field"><label className="port-name" htmlFor={pivot}>Held at</label>
      <select id={pivot} value={value.pivot ?? 'center'} onChange={(event) => onChange({ ...value, pivot: event.target.value as Placement2D['pivot'] })}>
        {PIVOTS.map((item) => <option key={item} value={item}>{PIVOT_NAMES[item]}</option>)}
      </select></div>
    {Object.keys(value).length > 0 && <button type="button" className="link place-reset" onClick={() => onChange(null)}>Reset placement</button>}
  </div>;
}
