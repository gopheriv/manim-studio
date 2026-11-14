import { useEffect, useState, type ClipboardEvent, type ReactNode } from 'react';
import { ArrowDown, ArrowUp, Plus, X } from 'lucide-react';
import type { ParameterDefinition, ParameterPresentation } from '../../../types';
import { validateArrayParameter } from '../../../parameterValidation';
import {
  addColumn, addListItem, addRow, itemLimits, moveListItem, newListItem, parseNumberList, parseTable, removeColumn,
  removeListItem, removeRow, tableLimits,
} from '../../../parameterEditing';
import { NumberCell, TextCell } from './cells';

export type ArrayEditorProps = {
  label: string;
  labelId: string;
  helpId: string;
  spec: ParameterDefinition;
  item: ParameterPresentation;
  value: unknown;
  onCommit: (value: unknown) => void;
  invalid?: boolean;
};

/** Validate with the shared array validator; only a valid value reaches the scene. Returns the error to show, if any. */
function useCommit(spec: ParameterDefinition, value: unknown, onCommit: (value: unknown) => void) {
  const [error, setError] = useState<string | undefined>();
  useEffect(() => { setError(undefined); }, [value]);
  const commit = (next: unknown) => {
    const issue = validateArrayParameter(next, spec);
    setError(issue);
    if (!issue) onCommit(next);
  };
  return { error, setError, commit };
}

function EditorError({ error }: { error?: string }) {
  return error ? <small className="parameter-error" role="alert">{error}</small> : null;
}

function RowActions({ label, index, count, canRemove, onMove, onRemove }: {
  label: string; index: number; count: number; canRemove: boolean; onMove?: (offset: -1 | 1) => void; onRemove: () => void;
}) {
  return <span className="row-actions">
    {onMove && <button type="button" className="icon-button" aria-label={`Move ${label} ${index + 1} up`} disabled={index === 0} onClick={() => onMove(-1)}><ArrowUp size={10} /></button>}
    {onMove && <button type="button" className="icon-button" aria-label={`Move ${label} ${index + 1} down`} disabled={index === count - 1} onClick={() => onMove(1)}><ArrowDown size={10} /></button>}
    <button type="button" className="icon-button" aria-label={`Remove ${label} ${index + 1}`} disabled={!canRemove} onClick={onRemove}><X size={10} /></button>
  </span>;
}

function AddButton({ children, disabled, onClick }: { children: ReactNode; disabled: boolean; onClick: () => void }) {
  return <button type="button" className="button button-quiet compact add-entry" disabled={disabled} onClick={onClick}><Plus size={10} />{children}</button>;
}

function sizeHint(count: number, min: number, max: number, noun: string): string {
  return min === max ? `${count} ${noun} (fixed)` : `${count} of ${min}–${max} ${noun}`;
}

/** A point as labelled coordinates: (x, y) or (x, y, z). */
export function PointEditor({ label, labelId, helpId, spec, item, value, onCommit, invalid }: ArrayEditorProps) {
  const size = spec.type === 'vector3' ? 3 : 2;
  const point = Array.isArray(value) ? value : [];
  const axes = item.axisLabels?.length === size ? item.axisLabels : ['x', 'y', 'z'].slice(0, size);
  const { error, commit } = useCommit(spec, value, onCommit);
  return <div className="point-editor" role="group" aria-labelledby={labelId} aria-describedby={helpId}>
    <div className="point-cells">{axes.map((axis, index) => <label key={axis} className="axis-cell"><span>{axis}</span>
      <NumberCell aria-label={`${label} ${axis}`} value={point[index]} step={item.step ?? 0.1} invalid={invalid}
        onValue={(next) => commit(Array.from({ length: size }, (_, position) => position === index ? next : point[position] ?? 0))} />
    </label>)}</div>
    <EditorError error={error} />
  </div>;
}

/** An ordered list of (x, y) points. Paste two columns of numbers to replace the list. */
export function PointListEditor({ label, labelId, helpId, spec, item, value, onCommit, invalid }: ArrayEditorProps) {
  const points = (Array.isArray(value) ? value : []) as unknown[][];
  const axes = item.axisLabels?.length === 2 ? item.axisLabels : ['x', 'y'];
  const { min, max } = itemLimits(spec);
  const { error, setError, commit } = useCommit(spec, value, onCommit);
  const paste = (event: ClipboardEvent) => {
    const text = event.clipboardData.getData('text');
    if (!/[\n\t,;]/.test(text.trim())) return;
    const table = parseTable(text, true);
    event.preventDefault();
    if (!table || table[0].length !== 2) { setError('Paste two numbers per line, for example "1, 2".'); return; }
    commit(table);
  };
  return <div className="list-editor" role="group" aria-labelledby={labelId} aria-describedby={helpId} onPaste={paste}>
    <div className="list-head"><span className="row-index" /><span>{axes[0]}</span><span>{axes[1]}</span><span className="row-actions" /></div>
    {points.map((point, index) => <div className="list-row" key={index}>
      <span className="row-index">{index + 1}</span>
      {[0, 1].map((axis) => <NumberCell key={axis} aria-label={`${label} ${index + 1} ${axes[axis]}`} value={Array.isArray(point) ? point[axis] : undefined}
        step={item.step ?? 0.1} invalid={invalid}
        onValue={(next) => commit(points.map((entry, position) => position === index ? [axis === 0 ? next : entry?.[0] ?? 0, axis === 1 ? next : entry?.[1] ?? 0] : entry))} />)}
      <RowActions label={label} index={index} count={points.length} canRemove={points.length > min}
        onMove={(offset) => commit(moveListItem(points, index, offset))} onRemove={() => commit(removeListItem(points, index, spec))} />
    </div>)}
    <div className="list-foot"><AddButton disabled={points.length >= max} onClick={() => commit(addListItem(points, newListItem(spec, points) as unknown[], spec))}>Add point</AddButton>
      <small>{sizeHint(points.length, min, max, 'points')}</small></div>
    <EditorError error={error} />
  </div>;
}

/** A list of numbers, text entries or colors. Paste several numbers at once to replace a number list. */
export function ListEditor({ label, labelId, helpId, spec, value, onCommit, invalid }: ArrayEditorProps) {
  const items = Array.isArray(value) ? value : [];
  const { min, max } = itemLimits(spec);
  const { error, setError, commit } = useCommit(spec, value, onCommit);
  const replace = (index: number, next: unknown) => commit(items.map((entry, position) => position === index ? next : entry));
  const noun = spec.type === 'number_list' ? 'values' : spec.type === 'color_list' ? 'colors' : 'entries';
  const paste = (event: ClipboardEvent) => {
    if (spec.type !== 'number_list') return;
    const text = event.clipboardData.getData('text');
    if (!/[\s,;]/.test(text.trim())) return;
    const numbers = parseNumberList(text);
    event.preventDefault();
    if (!numbers || !numbers.length) { setError('Paste numbers separated by commas, spaces or new lines.'); return; }
    commit(numbers);
  };
  return <div className={`list-editor list-${spec.type}`} role="group" aria-labelledby={labelId} aria-describedby={helpId} onPaste={paste}>
    {items.map((entry, index) => <div className="list-row" key={index}>
      <span className="row-index">{index + 1}</span>
      {spec.type === 'number_list' && <NumberCell aria-label={`${label} ${index + 1}`} value={entry} step={0.1} invalid={invalid} onValue={(next) => replace(index, next)} />}
      {spec.type === 'text_list' && <TextCell aria-label={`${label} ${index + 1}`} value={entry} maxLength={spec.max_length} invalid={invalid} onValue={(next) => replace(index, next)} />}
      {spec.type === 'color_list' && <span className="color-control"><input type="color" aria-label={`${label} ${index + 1}`} value={typeof entry === 'string' ? entry : '#58a6ff'}
        onChange={(event) => replace(index, event.target.value)} /><code>{String(entry)}</code></span>}
      <RowActions label={label} index={index} count={items.length} canRemove={items.length > min}
        onMove={(offset) => commit(moveListItem(items, index, offset))} onRemove={() => commit(removeListItem(items, index, spec))} />
    </div>)}
    {!items.length && <div className="list-empty">Empty</div>}
    <div className="list-foot"><AddButton disabled={items.length >= max} onClick={() => commit(addListItem(items, newListItem(spec, items), spec))}>Add</AddButton>
      <small>{sizeHint(items.length, min, max, noun)}</small></div>
    <EditorError error={error} />
  </div>;
}

/** A rectangular table of numbers or text. Paste rows from a spreadsheet to replace it. */
export function MatrixEditor({ label, labelId, helpId, spec, item, value, onCommit, invalid }: ArrayEditorProps) {
  const numeric = spec.type === 'matrix';
  const rows = (Array.isArray(value) ? value.filter(Array.isArray) : []) as unknown[][];
  const width = rows[0]?.length ?? 0;
  const { minRows, maxRows, minCols, maxCols } = tableLimits(spec);
  const { error, setError, commit } = useCommit(spec, value, onCommit);
  const headers = item.columnLabels?.length === width ? item.columnLabels : Array.from({ length: width }, (_, index) => String(index + 1));
  const replace = (row: number, column: number, next: unknown) => commit(rows.map((entries, y) => entries.map((entry, x) => y === row && x === column ? next : entry)));
  const paste = (event: ClipboardEvent) => {
    const text = event.clipboardData.getData('text');
    if (!/[\n\t]/.test(text.trim()) && !(numeric && /[,;]/.test(text))) return;
    const table = parseTable(text, numeric);
    event.preventDefault();
    if (!table) { setError('Paste a rectangular table: one row per line, cells separated by tabs or commas.'); return; }
    commit(table);
  };
  const fixedColumns = minCols === maxCols;
  return <div className="matrix-editor" role="group" aria-labelledby={labelId} aria-describedby={helpId} onPaste={paste}>
    <div className="matrix-scroll"><table><thead><tr><th scope="col" className="row-index" />
      {headers.map((header, column) => <th scope="col" key={column}><span>{header}</span>
        {!fixedColumns && <button type="button" className="icon-button" aria-label={`Remove ${label} column ${column + 1}`} disabled={width <= minCols}
          onClick={() => commit(removeColumn(rows, column, spec))}><X size={9} /></button>}</th>)}
      <th scope="col" /></tr></thead>
      <tbody>{rows.map((entries, row) => <tr key={row}><th scope="row" className="row-index">{row + 1}</th>
        {entries.map((entry, column) => <td key={column}>{numeric
          ? <NumberCell aria-label={`${label} row ${row + 1} ${item.columnLabels?.length === width ? headers[column] : `column ${column + 1}`}`} value={entry} step={0.1} invalid={invalid} onValue={(next) => replace(row, column, next)} />
          : <TextCell aria-label={`${label} row ${row + 1} column ${column + 1}`} value={entry} maxLength={spec.max_length} invalid={invalid} onValue={(next) => replace(row, column, next)} />}</td>)}
        <td><button type="button" className="icon-button" aria-label={`Remove ${label} row ${row + 1}`} disabled={rows.length <= minRows}
          onClick={() => commit(removeRow(rows, row, spec))}><X size={9} /></button></td></tr>)}</tbody></table></div>
    <div className="list-foot">
      <AddButton disabled={rows.length >= maxRows} onClick={() => commit(addRow(rows, spec))}>Row</AddButton>
      {!fixedColumns && <AddButton disabled={width >= maxCols} onClick={() => commit(addColumn(rows, spec))}>Column</AddButton>}
      <small>{rows.length} × {width}</small></div>
    <EditorError error={error} />
  </div>;
}

/** Bulk editing as text: a JSON array, or pasted numbers and tables in loose form. */
export function JsonEditor({ label, helpId, spec, value, onCommit, invalid }: ArrayEditorProps) {
  const [text, setText] = useState(JSON.stringify(value));
  const [error, setError] = useState<string | undefined>();
  useEffect(() => { setText(JSON.stringify(value)); setError(undefined); }, [value]);
  const commit = () => {
    let parsed: unknown;
    try { parsed = JSON.parse(text); } catch {
      parsed = spec.type === 'number_list' ? parseNumberList(text)
        : spec.type === 'matrix' || spec.type === 'vector_list' ? parseTable(text, true)
          : spec.type === 'text_matrix' ? parseTable(text, false) : null;
      if (parsed === null) { setError('Enter valid JSON.'); return; }
    }
    const issue = validateArrayParameter(parsed, spec);
    setError(issue);
    if (!issue) onCommit(parsed);
  };
  return <div className={`json-field ${error ? 'field-error' : ''}`}>
    <textarea value={text} aria-label={label} aria-invalid={Boolean(error || invalid)} aria-describedby={helpId} spellCheck={false}
      onChange={(event) => setText(event.target.value)} onBlur={commit} />
    <small className={error ? 'parameter-error' : undefined} role={error ? 'alert' : undefined}>{error ?? 'JSON array. Applied when you leave the box.'}</small>
  </div>;
}
