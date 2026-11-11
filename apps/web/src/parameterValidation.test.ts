import { describe, expect, it } from 'vitest';
import { validateArrayParameter } from './parameterValidation';

describe('validateArrayParameter', () => {
  it('checks the number and range of vector coordinates', () => {
    const spec = { type: 'vector3', default: [0, 0, 0], min_value: -5, max_value: 5 };
    expect(validateArrayParameter([0, 1], spec)).toBe('Enter exactly 3 coordinates.');
    expect(validateArrayParameter([0, 7, 2], spec)).toBe('Each coordinate must be at most 5.');
    expect(validateArrayParameter([-5, 1, 5], spec)).toBeUndefined();
  });

  it('requires a rectangular matrix of the specified size', () => {
    const spec = { type: 'matrix', default: [[1, 0], [0, 1]], min_rows: 2, max_rows: 2, min_cols: 2, max_cols: 2 };
    expect(validateArrayParameter([[1, 0], [0]], spec)).toBe('Use a rectangular table with exactly 2 columns.');
    expect(validateArrayParameter([[1, 0], [0, Infinity]], spec)).toBe('Use a finite number for each matrix entry.');
    expect(validateArrayParameter([[1, 0], [0, 1]], spec)).toBeUndefined();
  });
});
