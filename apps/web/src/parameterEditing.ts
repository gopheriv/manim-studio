import { writtenFormula } from './live/expression';
import type { BlockPresentation, ParameterDefinition, ParameterPresentation } from './types';
import { deepEqual } from './utils/deepEqual';

/** Pure editing logic for block parameters: presentation fallbacks, list and table operations, parsing and formatting. */

const WIDGET_BY_TYPE: Record<string, string> = {
  number: 'number', integer: 'integer', boolean: 'toggle', enum: 'select', color: 'color', text: 'text', formula: 'formula',
  vector: 'point', vector3: 'point3', vector_list: 'point_list', number_list: 'number_list', text_list: 'text_list',
  color_list: 'color_list', matrix: 'matrix', text_matrix: 'text_matrix',
};

export const ARRAY_TYPES = new Set(['vector', 'vector3', 'vector_list', 'matrix', 'text_list', 'number_list', 'color_list', 'text_matrix']);

/** What the editor shows when the API sent no presentation for a parameter (older servers, saved custom blocks). */
export function fallbackPresentation(name: string, spec: ParameterDefinition): ParameterPresentation {
  const label = name.replaceAll('_', ' ');
  return {
    label: label.charAt(0).toUpperCase() + label.slice(1),
    help: '',
    group: 'Options',
    widget: spec.type.startsWith('expression') ? 'expression' : WIDGET_BY_TYPE[spec.type] ?? 'text',
    ...(spec.type === 'enum' ? { optionLabels: Object.fromEntries((spec.options ?? []).map((option) => [option, option])) } : {}),
  };
}

export function parameterPresentation(presentation: BlockPresentation | undefined, name: string, spec: ParameterDefinition): ParameterPresentation {
  return presentation?.parameters[name] ?? fallbackPresentation(name, spec);
}

export function isParameterVisible(item: ParameterPresentation, parameters: Record<string, unknown>, connectedInputs: ReadonlySet<string>): boolean {
  const condition = item.visibleWhen;
  if (!condition) return true;
  if ('parameter' in condition) return condition.equals.some((expected) => sameValue(expected, parameters[condition.parameter]));
  return connectedInputs.has(condition.inputConnected) === condition.is;
}

export type ParameterGroup = { group: string; names: string[] };

/** Visible parameters in the block's group order; parameters keep their declaration order inside a group. */
export function groupParameters(
  specs: Record<string, ParameterDefinition>, presentation: BlockPresentation | undefined,
  parameters: Record<string, unknown>, connectedInputs: ReadonlySet<string>,
): ParameterGroup[] {
  const groups = new Map<string, string[]>((presentation?.groups ?? []).map((group) => [group, []]));
  for (const [name, spec] of Object.entries(specs)) {
    const item = parameterPresentation(presentation, name, spec);
    if (!isParameterVisible(item, parameters, connectedInputs)) continue;
    groups.set(item.group, [...(groups.get(item.group) ?? []), name]);
  }
  return [...groups].filter(([, names]) => names.length > 0).map(([group, names]) => ({ group, names }));
}

export function sameValue(left: unknown, right: unknown): boolean {
  return deepEqual(left, right);
}

// -- limits ---------------------------------------------------------------------------------------------------------

function limit(spec: ParameterDefinition, key: string, fallback: number): number {
  const value = spec[key];
  return typeof value === 'number' ? value : fallback;
}

export function itemLimits(spec: ParameterDefinition): { min: number; max: number } {
  return { min: limit(spec, 'min_items', 0), max: limit(spec, 'max_items', 100) };
}

export function tableLimits(spec: ParameterDefinition): { minRows: number; maxRows: number; minCols: number; maxCols: number } {
  return { minRows: limit(spec, 'min_rows', 1), maxRows: limit(spec, 'max_rows', 20), minCols: limit(spec, 'min_cols', 1), maxCols: limit(spec, 'max_cols', 20) };
}

// -- lists ----------------------------------------------------------------------------------------------------------

/** A sensible new entry: numbers and points continue from the last one, text and colors get a placeholder. */
export function newListItem(spec: ParameterDefinition, items: readonly unknown[]): unknown {
  const last = items.at(-1);
  if (spec.type === 'number_list') return typeof last === 'number' ? last : 0;
  if (spec.type === 'vector_list') return Array.isArray(last) ? [...last] : [0, 0];
  if (spec.type === 'color_list') return typeof last === 'string' ? last : '#58a6ff';
  return `Item ${items.length + 1}`;
}

export function addListItem<T>(items: readonly T[], item: T, spec: ParameterDefinition): T[] {
  return items.length >= itemLimits(spec).max ? [...items] : [...items, item];
}

export function removeListItem<T>(items: readonly T[], index: number, spec: ParameterDefinition): T[] {
  return items.length <= itemLimits(spec).min ? [...items] : items.filter((_, position) => position !== index);
}

export function moveListItem<T>(items: readonly T[], index: number, offset: -1 | 1): T[] {
  const target = index + offset;
  if (index < 0 || index >= items.length || target < 0 || target >= items.length) return [...items];
  const moved = [...items];
  [moved[index], moved[target]] = [moved[target], moved[index]];
  return moved;
}

// -- tables ---------------------------------------------------------------------------------------------------------

function blankCell(spec: ParameterDefinition): unknown {
  return spec.type === 'matrix' ? 0 : '0';
}

export function addRow(rows: readonly unknown[][], spec: ParameterDefinition): unknown[][] {
  if (rows.length >= tableLimits(spec).maxRows) return rows.map((row) => [...row]);
  const width = rows[0]?.length ?? Math.max(1, tableLimits(spec).minCols);
  return [...rows.map((row) => [...row]), Array.from({ length: width }, () => blankCell(spec))];
}

export function removeRow(rows: readonly unknown[][], index: number, spec: ParameterDefinition): unknown[][] {
  if (rows.length <= tableLimits(spec).minRows) return rows.map((row) => [...row]);
  return rows.filter((_, position) => position !== index).map((row) => [...row]);
}

export function addColumn(rows: readonly unknown[][], spec: ParameterDefinition): unknown[][] {
  if ((rows[0]?.length ?? 0) >= tableLimits(spec).maxCols) return rows.map((row) => [...row]);
  return rows.map((row) => [...row, blankCell(spec)]);
}

export function removeColumn(rows: readonly unknown[][], index: number, spec: ParameterDefinition): unknown[][] {
  if ((rows[0]?.length ?? 0) <= tableLimits(spec).minCols) return rows.map((row) => [...row]);
  return rows.map((row) => row.filter((_, position) => position !== index));
}

// -- parsing --------------------------------------------------------------------------------------------------------

/** A finite number from typed text, or null when the text is empty or not a number. */
export function parseNumber(text: string, integer = false): number | null {
  const trimmed = text.trim();
  if (trimmed === '') return null;
  const parsed = Number(trimmed);
  return !Number.isFinite(parsed) || (integer && !Number.isInteger(parsed)) ? null : parsed;
}

/** Numbers pasted from a spreadsheet, a CSV line or a JSON array: separated by commas, semicolons, spaces, tabs or newlines. */
export function parseNumberList(text: string): number[] | null {
  const tokens = text.replace(/[[\]]/g, ' ').split(/[\s,;]+/).filter(Boolean);
  const numbers = tokens.map((token) => parseNumber(token));
  return numbers.every((value): value is number => value !== null) ? numbers : null;
}

/** A table pasted as rows of text: one row per line, cells separated by tabs, commas or semicolons (or spaces for numbers). */
export function parseTable(text: string, numeric: boolean): unknown[][] | null {
  const lines = text.split(/\r?\n/).map((line) => line.trim()).filter(Boolean);
  if (!lines.length) return null;
  const rows = lines.map((line) => line.replace(/^\[+|\]+,?$/g, '').split(numeric ? /[\s,;]+/ : /\t|,|;/).map((cell) => cell.trim()).filter((cell) => cell !== ''));
  if (rows.some((row) => row.length !== rows[0].length || row.length === 0)) return null;
  if (!numeric) return rows;
  const parsed = rows.map((row) => row.map((cell) => parseNumber(cell)));
  return parsed.every((row) => row.every((value) => value !== null)) ? parsed : null;
}

// -- angles ---------------------------------------------------------------------------------------------------------

export function radiansToDegrees(radians: number): number {
  return radians * 180 / Math.PI;
}

export function degreesToRadians(degrees: number): number {
  return degrees * Math.PI / 180;
}

/** The same angle in the other unit, for showing beside an angle field: "= 90°" for radians, "= 1.571 rad" for degrees. */
export function angleCompanion(value: number, unit: string | undefined): string {
  if (!Number.isFinite(value)) return '';
  return unit === '°' ? `= ${formatNumber(degreesToRadians(value), 3)} rad` : `= ${formatNumber(radiansToDegrees(value), 1)}°`;
}

// -- formatting -----------------------------------------------------------------------------------------------------

export function formatNumber(value: number, digits = 3): string {
  if (!Number.isFinite(value)) return String(value);
  const rounded = Number(value.toFixed(digits));
  return String(Object.is(rounded, -0) ? 0 : rounded);
}

function plural(count: number, noun: string): string {
  return `${count} ${noun}${count === 1 ? '' : 's'}`;
}

/** A short, readable value for a node card: points as (1, 2), lists by size, options by their label. */
export function formatSummaryValue(value: unknown, spec: ParameterDefinition, item?: ParameterPresentation): string {
  const unit = item?.unit && item.unit.length <= 3 ? (item.unit === '°' ? '°' : ` ${item.unit}`) : '';
  if (typeof value === 'number') return `${formatNumber(value)}${unit}`;
  if (typeof value === 'boolean') return value ? 'On' : 'Off';
  if (spec.type === 'enum' && typeof value === 'string') return item?.optionLabels?.[value] ?? value;
  if (typeof value === 'string' && spec.type.startsWith('expression')) return formatSummaryValue(writtenFormula(value), { ...spec, type: 'text' });
  if (typeof value === 'string') return value.length > 28 ? `${value.slice(0, 27)}…` : value;
  if (!Array.isArray(value)) return '';
  if (spec.type === 'vector' || spec.type === 'vector3') {
    return `(${value.map((axis) => typeof axis === 'number' ? formatNumber(axis, 2) : '?').join(', ')})`;
  }
  if (spec.type === 'matrix' || spec.type === 'text_matrix') {
    const width = Array.isArray(value[0]) ? value[0].length : 0;
    return `${value.length} × ${width}`;
  }
  if (spec.type === 'vector_list') return plural(value.length, 'point');
  if (spec.type === 'color_list') return plural(value.length, 'color');
  if (spec.type === 'text_list' && value.length <= 3 && value.join(', ').length <= 28) return value.join(', ');
  if (spec.type === 'number_list' && value.length <= 4) return value.map((entry) => typeof entry === 'number' ? formatNumber(entry, 2) : '?').join(', ');
  return plural(value.length, spec.type === 'number_list' ? 'value' : 'item');
}

/** "0.05 to 8" style hint for a bounded number, or an empty string. */
export function rangeHint(spec: ParameterDefinition): string {
  if (typeof spec.min === 'number' && typeof spec.max === 'number') return `${formatNumber(spec.min)} to ${formatNumber(spec.max)}`;
  if (typeof spec.min === 'number') return `at least ${formatNumber(spec.min)}`;
  if (typeof spec.max === 'number') return `at most ${formatNumber(spec.max)}`;
  return '';
}
