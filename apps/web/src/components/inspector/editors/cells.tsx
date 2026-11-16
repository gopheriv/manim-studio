import { useEffect, useState, type InputHTMLAttributes } from 'react';
import { parseNumber } from '../../../parameterEditing';

type CellProps = Omit<InputHTMLAttributes<HTMLInputElement>, 'value' | 'onChange' | 'type'>;

/**
 * A number input that keeps what is typed locally and reports only finite numbers.
 * Clearing or half-typing a value never reaches the scene; leaving the field restores the last accepted value.
 */
export function NumberCell({ value, onValue, integer = false, invalid, ...rest }: CellProps & {
  value: unknown; onValue: (value: number) => void; integer?: boolean; invalid?: boolean;
}) {
  const committed = typeof value === 'number' && Number.isFinite(value) ? String(value) : '';
  const [text, setText] = useState(committed);
  useEffect(() => {
    setText((current) => current.trim() !== '' && Number(current) === Number(committed) ? current : committed);
  }, [committed]);
  const draftInvalid = parseNumber(text, integer) === null;
  return <input {...rest} type="number" value={text} aria-invalid={invalid || draftInvalid || undefined}
    title={draftInvalid ? `Enter ${integer ? 'a whole number' : 'a number'}; the last valid value (${committed}) is kept.` : rest.title}
    onChange={(event) => {
      setText(event.target.value);
      const parsed = parseNumber(event.target.value, integer);
      if (parsed !== null) onValue(parsed);
    }} onBlur={(event) => { setText(committed); rest.onBlur?.(event); }} />;
}

/** A text input for one entry of a list or table; the owner decides whether the new text is accepted. */
export function TextCell({ value, onValue, invalid, ...rest }: CellProps & { value: unknown; onValue: (value: string) => void; invalid?: boolean }) {
  const committed = typeof value === 'string' ? value : '';
  const [text, setText] = useState(committed);
  useEffect(() => { setText(committed); }, [committed]);
  return <input {...rest} type="text" value={text} aria-invalid={invalid || undefined}
    onChange={(event) => { setText(event.target.value); onValue(event.target.value); }}
    onBlur={(event) => { setText(committed); rest.onBlur?.(event); }} />;
}
