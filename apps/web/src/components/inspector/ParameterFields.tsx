import { useId, useState } from 'react';
import { RotateCcw } from 'lucide-react';
import type { ParameterDefinition, ParameterPresentation } from '../../types';
import { ARRAY_TYPES, angleCompanion, fallbackPresentation, rangeHint, sameValue } from '../../parameterEditing';
import { NumberCell } from './editors/cells';
import { JsonEditor, ListEditor, MatrixEditor, PointEditor, PointListEditor, type ArrayEditorProps } from './editors/arrays';

const WIDE_WIDGETS = new Set(['text', 'multiline', 'formula', 'expression', 'slider', 'point3', 'point_list', 'number_list', 'text_list',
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
  highlighted?: boolean;
  invalid?: boolean;
  showHelp?: boolean;
};

export function ParameterField({ name, spec, item: presented, value, onChange, highlighted, invalid, showHelp = true }: FieldProps) {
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
  const wide = WIDE_WIDGETS.has(item.widget) || (isArray && asJson) || longOptions;
  const className = ['parameter-field', `widget-${item.widget}`, wide && 'wide', highlighted && 'parameter-diagnostic'].filter(Boolean).join(' ');
  const shared = { id: controlId, 'aria-describedby': helpId, 'aria-invalid': invalid || undefined };

  let control: React.JSX.Element;
  if (isArray) {
    const Editor = asJson ? JsonEditor : ARRAY_EDITORS[item.widget] ?? JsonEditor;
    control = <Editor label={item.label} labelId={labelId} helpId={helpId} spec={spec} item={item} value={value} onCommit={onChange} invalid={invalid} />;
  } else if (spec.type === 'color') {
    control = <div className="color-control"><input {...shared} type="color" value={typeof value === 'string' ? value : '#58a6ff'} onChange={(event) => onChange(event.target.value)} /><code>{String(value)}</code></div>;
  } else if (spec.type === 'boolean') {
    control = <input {...shared} type="checkbox" checked={value === true} onChange={(event) => onChange(event.target.checked)} />;
  } else if (spec.type === 'enum') {
    control = <select {...shared} value={String(value)} onChange={(event) => onChange(event.target.value)}>
      {(spec.options ?? []).map((option) => <option key={option} value={option}>{item.optionLabels?.[option] ?? option}</option>)}</select>;
  } else if (spec.type === 'number' || spec.type === 'integer') {
    const integer = spec.type === 'integer';
    const number = <NumberCell {...shared} value={value} integer={integer} min={spec.min} max={spec.max} step={item.step ?? (integer ? 1 : 0.1)} invalid={invalid} onValue={onChange} />;
    if (item.widget === 'slider' && typeof spec.min === 'number' && typeof spec.max === 'number') {
      control = <div className="slider-control"><input type="range" aria-label={`${item.label} slider`} min={spec.min} max={spec.max} step={item.step ?? 0.01}
        value={typeof value === 'number' ? value : spec.min} onChange={(event) => onChange(Number(event.target.value))} />{number}</div>;
    } else if (item.widget === 'angle') {
      control = <div className="angle-control">{number}<span className="angle-companion">{typeof value === 'number' ? angleCompanion(value, item.unit) : ''}</span></div>;
    } else {
      control = number;
    }
  } else if (item.widget === 'multiline') {
    control = <textarea {...shared} value={String(value ?? '')} maxLength={spec.max_length} spellCheck={false} rows={3} onChange={(event) => onChange(event.target.value)} />;
  } else {
    const code = item.widget === 'expression' || item.widget === 'formula';
    control = <input {...shared} type="text" className={code ? 'code-input' : undefined} value={String(value ?? '')} maxLength={spec.max_length}
      spellCheck={code ? false : undefined} onChange={(event) => onChange(event.target.value)} />;
  }

  return <div className={className} data-parameter={name}>
    <div className="parameter-label">
      {isArray ? <span id={labelId} title={item.help || undefined}>{item.label}</span> : <label htmlFor={controlId} title={item.help || undefined}>{item.label}</label>}
      {item.unit && <span className="parameter-unit">{item.unit}</span>}
      <span className="parameter-tools">
        {isArray && <button type="button" className="parameter-tool" aria-pressed={asJson} title={asJson ? 'Back to the editor' : 'Edit as JSON, or paste a list'}
          aria-label={`Edit ${item.label} as JSON`} onClick={() => setAsJson((current) => !current)}>{'{ }'}</button>}
        {changed && <button type="button" className="parameter-tool" aria-label={`Reset ${item.label} to default`} title="Reset to default" onClick={() => onChange(spec.default)}><RotateCcw size={9} /></button>}
      </span>
    </div>
    {control}
    <small id={helpId} className={showHelp && help ? 'parameter-help' : 'visually-hidden'}>{help}</small>
  </div>;
}
