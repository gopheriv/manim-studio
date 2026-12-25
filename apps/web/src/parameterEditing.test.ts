import { describe, expect, it } from 'vitest';
import {
  addColumn, addListItem, addRow, angleCompanion, fallbackPresentation, formatSummaryValue, groupParameters, isParameterVisible,
  moveListItem, newListItem, parseNumber, parseNumberList, parseTable, rangeHint, removeColumn, removeListItem, removeRow,
} from './parameterEditing';
import type { BlockPresentation, ParameterDefinition, ParameterPresentation } from './types';

const item = (extra: Partial<ParameterPresentation> = {}): ParameterPresentation => ({ label: 'L', help: 'Help.', group: 'Shape', widget: 'number', ...extra });

describe('presentation', () => {
  it('falls back to a readable label and a widget for the type', () => {
    expect(fallbackPresentation('x_min', { type: 'number', default: 0 })).toMatchObject({ label: 'X min', widget: 'number', group: 'Options' });
    expect(fallbackPresentation('vertices', { type: 'vector_list', default: [] }).widget).toBe('point_list');
    expect(fallbackPresentation('expression', { type: 'expression2d', default: 'x' }).widget).toBe('expression');
    expect(fallbackPresentation('side', { type: 'enum', default: 'a', options: ['a', 'b'] }).optionLabels).toEqual({ a: 'a', b: 'b' });
  });

  it('shows a parameter only when its condition holds', () => {
    const whenLimit = item({ visibleWhen: { parameter: 'operation', equals: ['limit'] } });
    expect(isParameterVisible(whenLimit, { operation: 'limit' }, new Set())).toBe(true);
    expect(isParameterVisible(whenLimit, { operation: 'derivative' }, new Set())).toBe(false);
    const whenUnwired = item({ visibleWhen: { inputConnected: 'function', is: false } });
    expect(isParameterVisible(whenUnwired, {}, new Set())).toBe(true);
    expect(isParameterVisible(whenUnwired, {}, new Set(['function']))).toBe(false);
    expect(isParameterVisible(item(), {}, new Set())).toBe(true);
  });

  it('groups visible parameters in the block group order', () => {
    const specs: Record<string, ParameterDefinition> = {
      color: { type: 'color', default: '#58a6ff' }, radius: { type: 'number', default: 1 },
      point: { type: 'number', default: 0 }, x: { type: 'number', default: 0 },
    };
    const presentation: BlockPresentation = {
      icon: 'circle', summary: ['radius'], groups: ['Shape', 'Position', 'Style'], ports: { inputs: {}, outputs: {} },
      parameters: {
        color: item({ group: 'Style', widget: 'color' }), radius: item(), x: item({ group: 'Position' }),
        point: item({ group: 'Position', visibleWhen: { parameter: 'radius', equals: [2] } }),
      },
    };
    expect(groupParameters(specs, presentation, { radius: 1 }, new Set())).toEqual([
      { group: 'Shape', names: ['radius'] }, { group: 'Position', names: ['x'] }, { group: 'Style', names: ['color'] },
    ]);
    expect(groupParameters(specs, presentation, { radius: 2 }, new Set())[1]).toEqual({ group: 'Position', names: ['point', 'x'] });
    expect(groupParameters(specs, undefined, {}, new Set())).toEqual([{ group: 'Options', names: ['color', 'radius', 'point', 'x'] }]);
  });
});

describe('lists', () => {
  const numbers: ParameterDefinition = { type: 'number_list', default: [], min_items: 1, max_items: 3 };

  it('adds, removes and reorders within the item limits', () => {
    expect(addListItem([1, 2], 5, numbers)).toEqual([1, 2, 5]);
    expect(addListItem([1, 2, 3], 5, numbers)).toEqual([1, 2, 3]);
    expect(removeListItem([1, 2], 0, numbers)).toEqual([2]);
    expect(removeListItem([1], 0, numbers)).toEqual([1]);
    expect(moveListItem(['a', 'b', 'c'], 0, 1)).toEqual(['b', 'a', 'c']);
    expect(moveListItem(['a', 'b', 'c'], 2, 1)).toEqual(['a', 'b', 'c']);
    expect(moveListItem(['a', 'b', 'c'], 0, -1)).toEqual(['a', 'b', 'c']);
  });

  it('proposes a new entry that fits the list', () => {
    expect(newListItem(numbers, [1, 2.5])).toBe(2.5);
    expect(newListItem(numbers, [])).toBe(0);
    expect(newListItem({ type: 'vector_list', default: [] }, [[1, 2]])).toEqual([1, 2]);
    expect(newListItem({ type: 'color_list', default: [] }, [])).toBe('#58a6ff');
    expect(newListItem({ type: 'text_list', default: [] }, ['A'])).toBe('Item 2');
  });
});

describe('tables', () => {
  const matrix: ParameterDefinition = { type: 'matrix', default: [], min_rows: 1, max_rows: 3, min_cols: 2, max_cols: 3 };

  it('resizes within the row and column limits', () => {
    expect(addRow([[1, 2]], matrix)).toEqual([[1, 2], [0, 0]]);
    expect(addRow([[1, 2], [3, 4], [5, 6]], matrix)).toEqual([[1, 2], [3, 4], [5, 6]]);
    expect(removeRow([[1, 2], [3, 4]], 0, matrix)).toEqual([[3, 4]]);
    expect(removeRow([[1, 2]], 0, matrix)).toEqual([[1, 2]]);
    expect(addColumn([[1, 2], [3, 4]], matrix)).toEqual([[1, 2, 0], [3, 4, 0]]);
    expect(addColumn([[1, 2, 3]], matrix)).toEqual([[1, 2, 3]]);
    expect(removeColumn([[1, 2, 3]], 1, matrix)).toEqual([[1, 3]]);
    expect(removeColumn([[1, 2]], 0, matrix)).toEqual([[1, 2]]);
    expect(addRow([['a', 'b']], { type: 'text_matrix', default: [] })).toEqual([['a', 'b'], ['0', '0']]);
  });
});

describe('parsing', () => {
  it('reads numbers and rejects partial input', () => {
    expect(parseNumber(' 1.5 ')).toBe(1.5);
    expect(parseNumber('')).toBeNull();
    expect(parseNumber('1.')).toBe(1);
    expect(parseNumber('abc')).toBeNull();
    expect(parseNumber('2.5', true)).toBeNull();
    expect(parseNumber('-3', true)).toBe(-3);
  });

  it('reads pasted lists from spreadsheets, CSV and JSON', () => {
    expect(parseNumberList('1, 2,3')).toEqual([1, 2, 3]);
    expect(parseNumberList('1\t2\n3 4;5')).toEqual([1, 2, 3, 4, 5]);
    expect(parseNumberList('[0.2, 0.7, 1]')).toEqual([0.2, 0.7, 1]);
    expect(parseNumberList('1, two')).toBeNull();
    expect(parseNumberList('   ')).toEqual([]);
  });

  it('reads pasted tables', () => {
    expect(parseTable('1\t2\n3\t4', true)).toEqual([[1, 2], [3, 4]]);
    expect(parseTable('[1, 2],\n[3, 4]', true)).toEqual([[1, 2], [3, 4]]);
    expect(parseTable('1 2\n3', true)).toBeNull();
    expect(parseTable('x, y\n0, 1', false)).toEqual([['x', 'y'], ['0', '1']]);
    expect(parseTable('a\tb c\nd\te', false)).toEqual([['a', 'b c'], ['d', 'e']]);
    expect(parseTable('', true)).toBeNull();
  });
});

describe('formatting', () => {
  it('shows the other angle unit', () => {
    expect(angleCompanion(Math.PI / 2, 'rad')).toBe('= 90°');
    expect(angleCompanion(180, '°')).toBe('= 3.142 rad');
    expect(angleCompanion(Number.NaN, 'rad')).toBe('');
  });

  it('formats node-card values by type', () => {
    expect(formatSummaryValue(1.50000001, { type: 'number', default: 1 }, item({ unit: 'units' }))).toBe('1.5');
    expect(formatSummaryValue(55, { type: 'number', default: 1 }, item({ unit: '°' }))).toBe('55°');
    expect(formatSummaryValue(2, { type: 'number', default: 1 }, item({ unit: 'm' }))).toBe('2 m');
    expect(formatSummaryValue([1, 2], { type: 'vector', default: [0, 0] })).toBe('(1, 2)');
    expect(formatSummaryValue([[1, 2], [3, 4], [5, 6]], { type: 'vector_list', default: [] })).toBe('3 points');
    expect(formatSummaryValue([[1, 2, 3], [4, 5, 6]], { type: 'matrix', default: [] })).toBe('2 × 3');
    expect(formatSummaryValue([1, 2, 3, 4, 5], { type: 'number_list', default: [] })).toBe('5 values');
    expect(formatSummaryValue('2*x**2', { type: 'expression', default: 'x' })).toBe('2*x^2');
    expect(formatSummaryValue('2**3', { type: 'text', default: '' })).toBe('2**3');
    expect(formatSummaryValue([[1, 2]], { type: 'vector_list', default: [] })).toBe('1 point');
    expect(formatSummaryValue(['A', 'B'], { type: 'text_list', default: [] })).toBe('A, B');
    expect(formatSummaryValue('limit', { type: 'enum', default: 'limit', options: ['limit'] }, item({ optionLabels: { limit: 'Its limit' } }))).toBe('Its limit');
    expect(formatSummaryValue(true, { type: 'boolean', default: false })).toBe('On');
    expect(formatSummaryValue('x'.repeat(40), { type: 'text', default: '' })).toHaveLength(28);
  });

  it('describes a number range', () => {
    expect(rangeHint({ type: 'number', default: 1, min: 0.05, max: 8 })).toBe('0.05 to 8');
    expect(rangeHint({ type: 'number', default: 1, min: 0 })).toBe('at least 0');
    expect(rangeHint({ type: 'text', default: '' })).toBe('');
  });
});
