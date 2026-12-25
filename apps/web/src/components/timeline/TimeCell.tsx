import { useEffect, useState, type Ref } from 'react';

const clamp = (value: number, min: number) => Math.max(min, Math.round(value * 100) / 100);

/** A time in seconds with two decimals. Values outside the range are only corrected when the field is left. */
export function TimeCell({ label, value, min, onValue, inputRef, describedBy, className = 'time mono' }: {
  label: string; value: number; min: number; onValue: (value: number) => void; inputRef?: Ref<HTMLInputElement>; describedBy?: string; className?: string;
}) {
  const committed = value.toFixed(2);
  const [draft, setDraft] = useState<string | null>(null);
  useEffect(() => { setDraft((current) => current !== null && Number(current) !== Number(committed) ? null : current); }, [committed]);
  const parsed = draft === null || draft.trim() === '' ? NaN : Number(draft);
  const bad = draft !== null && !(Number.isFinite(parsed) && parsed >= min);
  const leave = () => {
    if (draft !== null && Number.isFinite(parsed) && parsed < min) onValue(min);
    setDraft(null);
  };
  return <input ref={inputRef} className={className} type="number" min={min} step="0.05" aria-label={label} aria-describedby={describedBy} aria-invalid={bad || undefined}
    title={bad ? `Enter ${min} or more seconds` : undefined} value={draft ?? committed}
    onChange={(event) => {
      const next = event.target.value;
      setDraft(next);
      const number = Number(next);
      if (next.trim() !== '' && Number.isFinite(number) && number >= min) onValue(clamp(number, min));
    }}
    onBlur={leave} onKeyDown={(event) => { if (event.key === 'Enter') leave(); }} />;
}
