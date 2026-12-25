import { useEffect, useRef } from 'react';

/** A slider that reports every step while it moves, and once more when it is let go. */
export function LiveRange({ label, title, value, min, max, step, onSlide, onSettle }: {
  label: string; title?: string; value: number; min: number; max: number; step: number; onSlide: (value: number) => void; onSettle?: () => void;
}) {
  const input = useRef<HTMLInputElement>(null);
  const settle = useRef(onSettle);
  useEffect(() => { settle.current = onSettle; }, [onSettle]);
  // React's onChange is the browser's "input" event; the browser's own "change" event marks the end of a drag or key press.
  useEffect(() => {
    const element = input.current;
    const done = () => settle.current?.();
    element?.addEventListener('change', done);
    return () => element?.removeEventListener('change', done);
  }, []);
  return <input ref={input} className="range" type="range" aria-label={label} title={title} min={min} max={max} step={step} value={value}
    onChange={(event) => onSlide(Number(event.target.value))} />;
}
