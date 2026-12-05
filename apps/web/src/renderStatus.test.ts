import { describe, expect, it } from 'vitest';
import { exportFormat, formatElapsed } from './renderStatus';

describe('formatElapsed', () => {
  it('shows minutes and zero-padded seconds', () => {
    expect(formatElapsed(0)).toBe('0:00');
    expect(formatElapsed(7.9)).toBe('0:07');
    expect(formatElapsed(112)).toBe('1:52');
    expect(formatElapsed(-3)).toBe('0:00');
  });
});

describe('exportFormat', () => {
  it('names the preset size and frame rate an export will have', () => {
    expect(exportFormat({ quality: 'preview', frameRate: 30 })).toEqual({ label: '480p', detail: '854×480 · 30 fps' });
    expect(exportFormat({ quality: 'production', frameRate: 30 })).toEqual({ label: '1080p', detail: '1920×1080 · 30 fps' });
  });

  it('uses a custom pixel size when the scene sets one', () => {
    expect(exportFormat({ quality: 'preview', frameRate: 12, pixelWidth: 320, pixelHeight: 180 }))
      .toEqual({ label: '180p', detail: '320×180 · 12 fps' });
  });
});
