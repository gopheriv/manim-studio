import { describe, expect, it } from 'vitest';
import { fitViewOptions, minimapSize } from './canvasLayout';

describe('minimapSize', () => {
  it('keeps the minimap in the canvas of a 1280 × 720 window or larger', () => {
    expect(minimapSize(735, 301)).toEqual({ width: 200, height: 150 });
    expect(minimapSize(853, 481)).toEqual({ width: 200, height: 150 });
  });

  it('hides the minimap in a small window', () => {
    // An 800 × 510 window leaves a canvas of about 430 × 220 px; the narrowest supported 1050 px one about 490 × 360.
    expect(minimapSize(428, 221)).toBeNull();
    expect(minimapSize(493, 356)).toBeNull();
    expect(minimapSize(900, 230)).toBeNull();
  });
});

describe('fitViewOptions', () => {
  it('reserves room on the right for the minimap only when it is shown', () => {
    expect(fitViewOptions({ width: 200, height: 150 }).padding.right).toBe('232px');
    expect(fitViewOptions(null).padding.right).toBe('32px');
  });
});
