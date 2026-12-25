import { describe, expect, it } from 'vitest';
import { heldSeconds } from './audioHold';
import { blockLimits } from './blockLimits';
import type { BlockCapabilities, ComponentDefinition } from './types';

const block = (capabilities: Partial<BlockCapabilities>, executionBehavior: ComponentDefinition['executionBehavior'] = 'object') =>
  ({ executionBehavior, capabilities: { dimension: '2d', requiresTex: false, opengl: true, previewSupport: 'exact', costHint: 'fast', ...capabilities } }) as ComponentDefinition;
const plain = { texMissing: false, movable: false };

describe('how a selected block can be seen', () => {
  it('says what the live picture shows', () => {
    expect(blockLimits(block({}), plain)).toEqual({ text: 'Fast geometry shows this as Manim draws it.', needsFrame: false });
    expect(blockLimits(block({}), { ...plain, movable: true })!.text).toContain('Drag it on the stage');
    expect(blockLimits(block({ previewSupport: 'approximate' }), plain)!.text).toContain('Preview frame shows the final look');
  });
  it('offers a rendered picture for what only Manim can draw', () => {
    expect(blockLimits(block({ previewSupport: 'native', stageEditable: true }), plain)).toEqual({ text: 'Fast geometry cannot show this block.', needsFrame: true });
    expect(blockLimits(block({ previewSupport: 'native' }, 'animation'), plain)!.needsFrame).toBe(true);
  });
  it('says what the renderer needs, and only when it matters', () => {
    expect(blockLimits(block({ costHint: 'heavy' }), plain)!.text).toContain('slow to draw without the graphics card');
    expect(blockLimits(block({ costHint: 'heavy', opengl: false }), plain)!.text).toMatch(/slow to draw\. Only Cairo/);
    expect(blockLimits(block({ requiresTex: true }), plain)!.text).not.toContain('LaTeX');
    expect(blockLimits(block({ requiresTex: true }), { ...plain, texMissing: true })!.text).toContain('built-in formulas');
  });
  it('stays silent for an ordinary animation and an older API', () => {
    expect(blockLimits(block({}, 'animation'), plain)).toBeNull();
    expect(blockLimits({ inputs: [] } as unknown as ComponentDefinition, plain)).toBeNull();
  });
});

describe('sound that outlasts the animation', () => {
  const timeline = [{ start: 0, duration: 2 }, { start: 2, duration: 1 }];
  it('is the time the last picture is held', () => {
    expect(heldSeconds(timeline, [{ start: 1, duration: 4, muted: false }])).toBe(2);
    expect(heldSeconds(timeline, [{ start: 1, duration: 4, muted: true }, { start: 0, duration: 3.04, muted: false }])).toBe(0);
    expect(heldSeconds([], [{ start: 0, duration: 4, muted: false }])).toBe(0);
  });
});
