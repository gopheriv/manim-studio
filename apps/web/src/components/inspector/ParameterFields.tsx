import { useEffect, useId, useState } from 'react';
import { RotateCcw } from 'lucide-react';
import type { ParameterDefinition, ParameterPresentation } from '../../types';
import { ARRAY_TYPES, angleCompanion, fallbackPresentation, rangeHint, sameValue } from '../../parameterEditing';
import { parseExpression, rightSide, writtenFormula } from '../../live/expression';
import { NumberCell } from './editors/cells';
import type { MenuPoint } from '../layout/MenuBar';
import { LiveRange } from '../stage/LiveRange';
import { ColorWell } from '../stage/SelectionToolbar';
import { JsonEditor, ListEditor, MatrixEditor, PointEditor, PointListEditor, type ArrayEditorProps } from './editors/arrays';

const HEX = /^#[0-9a-f]{6}$/i;
const WIDE_WIDGETS = new Set(['multiline', 'point3', 'point_list', 'number_list', 'text_list',
  'color_list', 'matrix', 'text_matrix']);

const ARRAY_EDITORS: Record<string, (props: ArrayEditorProps) => React.JSX.Element> = {
  point: PointEditor, point3: PointEditor, point_list: PointListEditor, number_list: ListEditor, text_list: ListEditor,
  color_list: ListEditor, matrix: MatrixEditor, text_matrix: MatrixEditor,
};

type FieldProps = {
  name: string;
  spec: ParameterDefinition;
  /** Editor presentation from the block catalog; a readable fallback is derived when it is missing. */
  item?: ParameterPresentation;
  value: unknown;
  onChange: (value: unknown) => void;
  /** Tries a value on the stage while its slider moves; `onSettle` keeps the last one. */
  onSlide?: (value: number) => void;
  onSettle?: () => void;
  /** Offers a slider for a number whose limits come from the scene, not from the block. */
  range?: readonly [number, number];
  highlighted?: boolean;
  invalid?: boolean;
  showHelp?: boolean;
  /** Lets the parameter follow other blocks. `editor` replaces the control while it does. */
  fx?: { on: boolean; open: (at: MenuPoint) => void; editor?: React.ReactNode };
};

/** A swatch that opens the colour picker, and the colour as text. Only a complete colour reaches the scene. */
function ColorField({ label, value, onChange, ...shared }: {
  label: string; value: string; onChange: (value: string) => void; id: string; 'aria-describedby': string; 'aria-invalid'?: boolean;
}) {
  const [draft, setDraft] = useState<string | null>(null);
  useEffect(() => { setDraft(null); }, [value]);
  const bad = draft !== null && !HEX.test(draft);
  return <span className={`box${bad ? ' bad' : ''}`}>
    <ColorWell label={`Pick ${label}`} value={HEX.test(value) ? value : '#000000'} onCommit={onChange} />
    <input {...shared} type="text" className="mono" spellCheck={false} maxLength={7} aria-invalid={bad || shared['aria-invalid']} title={bad ? 'Enter a color such as #58a6ff' : undefined}
      value={draft ?? value} onBlur={() => setDraft(null)}
      onChange={(event) => { setDraft(event.target.value); if (HEX.test(event.target.value)) onChange(event.target.value.toLowerCase()); }} />
  </span>;
}

/** A formula. What is typed stays as it is until the field is left. The scene check below the graph says what is wrong with it. */
function FormulaField({ value, variables, onChange, 'aria-invalid': invalid, ...shared }: {
  value: string; variables: readonly string[]; onChange: (value: string) => void; id: string; 'aria-describedby': string; 'aria-invalid'?: boolean; maxLength?: number;
}) {
  const [draft, setDraft] = useState<string | null>(null);
  useEffect(() => { setDraft((current) => current === value ? current : null); }, [value]);
  const shown = draft ?? writtenFormula(value);
  const bad = !parseExpression(rightSide(shown, variables) ?? '', variables);
  return <input {...shared} type="text" className="mono" spellCheck={false} aria-invalid={bad || invalid} title={bad ? 'This formula cannot be read yet, for example 2x^2 or sin(3x)' : undefined}
    value={shown} onBlur={() => setDraft(null)} onChange={(event) => { setDraft(event.target.value); onChange(event.target.value); }} />;
}

export function ParameterField({ name, spec, item: presented, value, onChange, onSlide, onSettle, range: reach, highlighted, invalid, showHelp = true, fx }: FieldProps) {
  const item = presented ?? fallbackPresentation(name, spec);
  const controlId = useId();
  const labelId = useId();
  const helpId = useId();
  const [asJson, setAsJson] = useState(false);
  const isArray = ARRAY_TYPES.has(spec.type);
  const changed = !sameValue(value, spec.default);
  const range = spec.type === 'number' || spec.type === 'integer' ? rangeHint(spec) : '';
  const variables = item.variables?.length ? `Variable${item.variables.length > 1 ? 's' : ''}: ${item.variables.join(', ')}.` : '';
  const help = [item.help, variables, range && `Range: ${range}.`].filter(Boolean).join(' ');
  // A select whose option labels are sentences needs the full row.
  const longOptions = spec.type === 'enum' && Object.values(item.optionLabels ?? {}).some((option) => option.length > 16);
  const wide = WIDE_WIDGETS.has(item.widget) || (isArray && asJson) || longOptions || Boolean(fx?.editor);
  const className = ['parameter-field', `widget-${item.widget}`, wide && 'wide', highlighted && 'parameter-diagnostic'].filter(Boolean).join(' ');
  const shared = { id: controlId, 'aria-describedby': helpId, 'aria-invalid': invalid || undefined };

  let control: React.JSX.Element;
  if (isArray) {
    const Editor = asJson ? JsonEditor : ARRAY_EDITORS[item.widget] ?? JsonEditor;
    control = <Editor label={item.label} labelId={labelId} helpId={helpId} spec={spec} item={item} value={value} onCommit={onChange} invalid={invalid} />;
  } else if (spec.type === 'color') {
    control = <ColorField {...shared} label={item.label} value={typeof value === 'string' ? value : ''} onChange={onChange} />;
  } else if (spec.type === 'boolean') {
    control = <input {...shared} className="check" type="checkbox" checked={value === true} onChange={(event) => onChange(event.target.checked)} />;
  } else if (spec.type === 'enum') {
    control = <select {...shared} value={String(value)} onChange={(event) => onChange(event.target.value)}>
      {(spec.options ?? []).map((option) => <option key={option} value={option}>{item.optionLabels?.[option] ?? option}</option>)}</select>;
  } else if (spec.type === 'number' || spec.type === 'integer') {
    const integer = spec.type === 'integer';
    const number = <NumberCell {...shared} value={value} integer={integer} min={spec.min} max={spec.max} step={item.step ?? (integer ? 1 : 0.1)} invalid={invalid} onValue={onChange} />;
    const limits = item.widget === 'slider' && typeof spec.min === 'number' && typeof spec.max === 'number' ? [spec.min, spec.max] as const : reach;
    if (limits) {
      control = <div className="num"><LiveRange label={`${item.label} slider`} min={limits[0]} max={limits[1]} step={item.step ?? 0.01}
        value={typeof value === 'number' ? value : limits[0]} onSlide={onSlide ?? onChange} onSettle={onSettle} />{number}</div>;
    } else if (item.widget === 'angle') {
      control = <div className="angle-control">{number}<span className="angle-companion">{typeof value === 'number' ? angleCompanion(value, item.unit) : ''}</span></div>;
    } else {
      control = number;
    }
  } else if (item.widget === 'multiline') {
    control = <textarea {...shared} value={String(value ?? '')} maxLength={spec.max_length} spellCheck={false} rows={3} onChange={(event) => onChange(event.target.value)} />;
  } else if (item.widget === 'expression') {
    control = <FormulaField {...shared} value={String(value ?? '')} variables={item.variables ?? ['x']} maxLength={spec.max_length} onChange={onChange} />;
  } else {
    const code = item.widget === 'formula';
    control = <input {...shared} type="text" className={code ? 'mono' : undefined} value={String(value ?? '')} maxLength={spec.max_length}
      spellCheck={code ? false : undefined} onChange={(event) => onChange(event.target.value)} />;
  }

  return <div className={className} data-parameter={name}>
    <div className="parameter-label">
      {isArray ? <span id={labelId} title={item.help || undefined}>{item.label}</span> : <label htmlFor={controlId} title={item.help || undefined}>{item.label}</label>}
      {item.unit && <span className="parameter-unit">{item.unit}</span>}
      <span className="parameter-tools">
        {fx && <button type="button" className={`parameter-tool fx${fx.on ? ' on' : ''}`} aria-haspopup="menu" aria-pressed={fx.on}
          aria-label={`Let ${item.label} follow another block`} title={fx.on ? 'Follows an expression' : 'Follow a tracker or another block'}
          onClick={(event) => { const box = event.currentTarget.getBoundingClientRect(); fx.open({ x: box.left, y: box.bottom + 4 }); }}>fx</button>}
        {isArray && !fx?.editor && <button type="button" className="parameter-tool" aria-pressed={asJson} title={asJson ? 'Back to the editor' : 'Edit as JSON, or paste a list'}
          aria-label={`Edit ${item.label} as JSON`} onClick={() => setAsJson((current) => !current)}>{'{ }'}</button>}
        {changed && !fx?.on && <button type="button" className="parameter-tool" aria-label={`Reset ${item.label} to default`} title="Reset to default" onClick={() => onChange(spec.default)}><RotateCcw size={9} /></button>}
      </span>
    </div>
    {fx?.editor ?? control}
    <small id={helpId} className={showHelp && help ? 'parameter-help' : 'visually-hidden'}>{help}</small>
  </div>;
}
