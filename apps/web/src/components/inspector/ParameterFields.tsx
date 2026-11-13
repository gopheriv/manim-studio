import { useEffect, useId, useState } from 'react';
import type { ComponentDefinition } from '../../types';
import { validateArrayParameter } from '../../parameterValidation';

export function ParameterField({ name, spec, value, onChange, highlighted, invalid }: { name: string; spec: ComponentDefinition['parameters'][string]; value: unknown; onChange: (value: unknown) => void; highlighted?: boolean; invalid?: boolean }) {
  const label = name.replaceAll('_', ' ');
  const className = highlighted ? 'parameter-field parameter-diagnostic' : 'parameter-field';
  if (spec.type === 'color') return <label className={className}><span>{label}</span><div className="color-control"><input aria-label={label} aria-invalid={invalid || undefined} type="color" value={typeof value === 'string' ? value : '#58a6ff'} onChange={(event) => onChange(event.target.value)} /><code>{String(value)}</code></div></label>;
  if (spec.type === 'boolean') return <label className={className}><span>{label}</span><input aria-label={label} aria-invalid={invalid || undefined} type="checkbox" checked={value === true} onChange={(event) => onChange(event.target.checked)} /></label>;
  if (spec.type === 'enum') return <label className={className}><span>{label}</span><select aria-invalid={invalid || undefined} value={String(value)} onChange={(event) => onChange(event.target.value)}>{(spec.options ?? []).map((option) => <option key={option} value={option}>{option}</option>)}</select></label>;
  if (['vector', 'vector3', 'vector_list', 'matrix', 'text_list', 'number_list', 'color_list', 'text_matrix'].includes(spec.type)) return <JsonParameter name={label} spec={spec} value={value} onCommit={onChange} className={className} invalid={invalid} />;
  if (spec.type === 'number' || spec.type === 'integer') return <NumberParameter label={label} spec={spec} value={value} onCommit={onChange} className={className} invalid={invalid} />;
  return <label className={className}><span>{label}</span><input aria-invalid={invalid || undefined} type="text" value={String(value ?? '')} maxLength={spec.max_length} onChange={(event) => onChange(event.target.value)} /></label>;
}

export function NumberParameter({ label, spec, value, onCommit, className, invalid }: { label: string; spec: ComponentDefinition['parameters'][string]; value: unknown; onCommit: (value: unknown) => void; className: string; invalid?: boolean }) {
  const integer = spec.type === 'integer';
  const committed = typeof value === 'number' && Number.isFinite(value) ? String(value) : '';
  // Keep the typed text locally so clearing or half-typing a value never stores 0, NaN or null.
  const [text, setText] = useState(committed);
  useEffect(() => {
    setText((current) => current.trim() !== '' && Number(current) === Number(committed) ? current : committed);
  }, [committed]);
  const parse = (raw: string) => {
    const parsed = Number(raw);
    return raw.trim() === '' || !Number.isFinite(parsed) || (integer && !Number.isInteger(parsed)) ? null : parsed;
  };
  const draftInvalid = parse(text) === null;
  return <label className={className}><span>{label}</span><input aria-invalid={invalid || draftInvalid || undefined} type="number" min={spec.min} max={spec.max} step={integer ? 1 : 0.1}
    title={draftInvalid ? `Enter ${integer ? 'a whole number' : 'a number'}; the last valid value (${committed}) is kept.` : undefined}
    value={text} onChange={(event) => {
      setText(event.target.value);
      const parsed = parse(event.target.value);
      if (parsed !== null) onCommit(parsed);
    }} onBlur={() => setText(committed)} /></label>;
}

export function JsonParameter({ name, spec, value, onCommit, className, invalid }: { name: string; spec: ComponentDefinition['parameters'][string]; value: unknown; onCommit: (value: unknown) => void; className: string; invalid?: boolean }) {
  const [text, setText] = useState(JSON.stringify(value));
  const [error, setError] = useState<string | undefined>();
  const helpId = useId();
  useEffect(() => { setText(JSON.stringify(value)); setError(undefined); }, [value]);
  const commit = () => {
    let parsed: unknown;
    try { parsed = JSON.parse(text); } catch { setError('Enter valid JSON.'); return; }
    const issue = validateArrayParameter(parsed, spec);
    setError(issue);
    if (!issue) onCommit(parsed);
  };
  return <label className={`${className} json-field ${error ? 'field-error' : ''}`}><span>{name}</span>
    <textarea value={text} aria-label={name} aria-invalid={Boolean(error || invalid)} aria-describedby={helpId} spellCheck={false}
      onChange={(event) => setText(event.target.value)} onBlur={commit} />
    <small id={helpId}>{error ?? 'JSON array'}</small>
  </label>;
}
