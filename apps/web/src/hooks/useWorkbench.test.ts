import { describe, expect, it } from 'vitest';
import { parseWorkbench } from './useWorkbench';

describe('saved editor layout', () => {
  it('starts in Split with the tracks shown', () => {
    expect(parseWorkbench(null)).toEqual({ mode: 'split', drawer: null, theme: 'dark', tracks: true, magnet: true, minimap: false });
  });

  it('restores what was saved and ignores what it does not know', () => {
    expect(parseWorkbench('{"mode":"graph","drawer":"ask","theme":"light","tracks":false,"magnet":false,"minimap":true}'))
      .toEqual({ mode: 'graph', drawer: 'ask', theme: 'light', tracks: false, magnet: false, minimap: true });
    expect(parseWorkbench('{"mode":"cinema","drawer":7,"theme":"blue"}')).toEqual(parseWorkbench(null));
    expect(parseWorkbench('not json')).toEqual(parseWorkbench(null));
    expect(parseWorkbench('null')).toEqual(parseWorkbench(null));
  });
});
