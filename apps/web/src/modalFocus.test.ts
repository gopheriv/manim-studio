import { describe, expect, it } from 'vitest';
import { trappedFocusIndex } from './modalFocus';

describe('modal focus trap', () => {
  it('wraps Tab from the last control to the first and Shift+Tab back', () => {
    expect(trappedFocusIndex(4, 3, false)).toBe(0);
    expect(trappedFocusIndex(4, 0, true)).toBe(3);
  });

  it('leaves moves that stay inside the dialog to the browser', () => {
    expect(trappedFocusIndex(4, 1, false)).toBeNull();
    expect(trappedFocusIndex(4, 2, true)).toBeNull();
  });

  it('pulls focus that escaped the dialog back inside', () => {
    expect(trappedFocusIndex(4, -1, false)).toBe(0);
    expect(trappedFocusIndex(4, -1, true)).toBe(3);
  });

  it('does nothing in a dialog without controls', () => {
    expect(trappedFocusIndex(0, -1, false)).toBeNull();
  });
});
