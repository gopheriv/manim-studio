import { describe, expect, it } from 'vitest';
import { DEFAULT_PANEL_SIZES, clampPanelSize, parsePanelSizes, resizePanel } from './panelLayout';

describe('resizable panel layout', () => {
  it('resizes each panel in the direction its divider moves', () => {
    expect(resizePanel(DEFAULT_PANEL_SIZES, 'library', 24)).toEqual({ library: 259, inspector: 314 });
    expect(resizePanel(DEFAULT_PANEL_SIZES, 'inspector', -24)).toEqual({ library: 235, inspector: 338 });
  });

  it('keeps side panels within the canvas-safe width range', () => {
    expect(clampPanelSize('library', 900)).toBe(300);
    expect(clampPanelSize('library', 80)).toBe(180);
    expect(clampPanelSize('inspector', 900)).toBe(360);
    expect(clampPanelSize('inspector', 100)).toBe(240);
  });

  it('restores validated sizes from local preferences', () => {
    expect(parsePanelSizes('{"library":276,"inspector":343}')).toEqual({ library: 276, inspector: 343 });
    expect(parsePanelSizes('{"library":1200,"inspector":-2}')).toEqual({ library: 300, inspector: 240 });
    expect(parsePanelSizes('not-json')).toEqual(DEFAULT_PANEL_SIZES);
  });
});
