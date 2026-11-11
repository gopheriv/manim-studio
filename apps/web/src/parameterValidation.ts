import type { ParameterDefinition } from './types';

export function validateArrayParameter(value: unknown, spec: ParameterDefinition): string | undefined {
  if (!Array.isArray(value)) return 'Enter a JSON array.';

  const limits = (min: string, max: string, defaults: [number, number]): [number, number] => [
    typeof spec[min] === 'number' ? spec[min] : defaults[0],
    typeof spec[max] === 'number' ? spec[max] : defaults[1],
  ];
  const describeRange = (min: number, max: number) => min === max ? `exactly ${min}` : `${min} to ${max}`;
  const textError = (item: unknown, defaultLimit: number): string | undefined => {
    const maxLength = spec.max_length ?? defaultLimit;
    if (typeof item !== 'string' || !item.trim() || Array.from(item).length > maxLength) {
      return `Use non-empty text of up to ${maxLength} characters in each entry.`;
    }
    return undefined;
  };
  const numberError = (items: unknown[], noun: string): string | undefined => {
    for (const item of items) {
      if (typeof item !== 'number' || !Number.isFinite(item)) return `Use a finite number for each ${noun}.`;
      if (typeof spec.min_value === 'number' && item < spec.min_value) return `Each ${noun} must be at least ${spec.min_value}.`;
      if (typeof spec.max_value === 'number' && item > spec.max_value) return `Each ${noun} must be at most ${spec.max_value}.`;
    }
    return undefined;
  };

  if (spec.type === 'vector' || spec.type === 'vector3') {
    const size = spec.type === 'vector' ? 2 : 3;
    if (value.length !== size) return `Enter exactly ${size} coordinates.`;
    return numberError(value, 'coordinate');
  }
  if (spec.type === 'matrix' || spec.type === 'text_matrix') {
    const [minRows, maxRows] = limits('min_rows', 'max_rows', [1, 20]);
    if (value.length < minRows || value.length > maxRows) return `Enter ${describeRange(minRows, maxRows)} rows.`;
    const width = Array.isArray(value[0]) ? value[0].length : 0;
    const [minCols, maxCols] = limits('min_cols', 'max_cols', [1, 20]);
    if (width < minCols || width > maxCols || value.some((row) => !Array.isArray(row) || row.length !== width)) {
      return `Use a rectangular table with ${describeRange(minCols, maxCols)} columns.`;
    }
    return spec.type === 'matrix' ? numberError(value.flat(), 'matrix entry') : value.flat().map((item) => textError(item, 120)).find(Boolean);
  }

  const [minItems, maxItems] = limits('min_items', 'max_items', [0, 100]);
  if (value.length < minItems || value.length > maxItems) return `Enter ${describeRange(minItems, maxItems)} items.`;
  if (spec.type === 'number_list') return numberError(value, 'entry');
  if (spec.type === 'text_list') return value.map((item) => textError(item, 120)).find(Boolean);
  if (spec.type === 'color_list' && value.some((item) => typeof item !== 'string' || !/^#[0-9a-f]{6}$/i.test(item))) {
    return 'Use six-digit hex colors such as #58a6ff.';
  }
  if (spec.type === 'vector_list' && value.some((item) => !Array.isArray(item) || item.length !== 2 || item.some((axis) => typeof axis !== 'number' || !Number.isFinite(axis)))) {
    return 'Enter pairs of finite coordinates.';
  }
  return undefined;
}
