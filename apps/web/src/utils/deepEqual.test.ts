import { describe, expect, it } from 'vitest';
import { deepEqual } from './deepEqual';

describe('deepEqual', () => {
  it('compares primitives including NaN and signed zero accurately', () => {
    expect(deepEqual(1, 1)).toBe(true);
    expect(deepEqual('abc', 'abc')).toBe(true);
    expect(deepEqual(null, null)).toBe(true);
    expect(deepEqual(NaN, NaN)).toBe(true);
    expect(deepEqual(1, '1')).toBe(false);
    expect(deepEqual(null, {})).toBe(false);
    expect(deepEqual(undefined, null)).toBe(false);
  });

  it('never enumerates or reads an identical parameter object, including shared nested references', () => {
    const parameters = new Proxy({ radius: 3 }, {
      ownKeys: () => { throw new Error('identical object was traversed'); },
      get: () => { throw new Error('identical parameter was read'); },
    });
    expect(deepEqual(parameters, parameters)).toBe(true);
    expect(deepEqual({ parameters }, { parameters })).toBe(true);
    expect(deepEqual(-0, 0)).toBe(false);
  });

  it('compares nested arrays and objects regardless of object key order', () => {
    expect(deepEqual({ a: 1, b: [2, { c: true, d: 'x' }] }, { b: [2, { d: 'x', c: true }], a: 1 })).toBe(true);
    expect(deepEqual({ a: 1, b: [2, 3] }, { a: 1, b: [3, 2] })).toBe(false);
    expect(deepEqual({ a: 1 }, { a: 1, b: undefined })).toBe(false);
    expect(deepEqual([1, 2], { 0: 1, 1: 2 })).toBe(false);
  });
});
