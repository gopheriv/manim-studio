import { describe, expect, it } from 'vitest';
import { animationCount, recoveries, renderNeeds, resolveBackend, reuseText, timeLeft } from './renderRecovery';
import type { ComponentDefinition, RenderJob } from './types';

const components = [
  { id: 'three_d.sphere', capabilities: { dimension: '3d', requiresTex: false, opengl: true } },
  { id: 'typography.formula', capabilities: { dimension: '2d', requiresTex: true, opengl: true } },
  { id: 'layout.set_sheen', capabilities: { dimension: '2d', requiresTex: false, opengl: false } },
] as unknown as ComponentDefinition[];
const needs = (...ids: string[]) => renderNeeds(ids.map((componentId) => ({ componentId })), components);
const gpu = { cairo: true, opengl: true, nvenc: false };
const job = (patch: Partial<RenderJob>): RenderJob => ({ id: 'j', status: 'running', createdAt: '', updatedAt: '', ...patch });

describe('automatic renderer', () => {
  it('uses the graphics card only for 3D scenes it can draw', () => {
    expect(resolveBackend('auto', needs('three_d.sphere'), gpu)).toBe('opengl');
    expect(resolveBackend('auto', needs('typography.formula'), gpu)).toBe('cairo');
    expect(resolveBackend('auto', needs('three_d.sphere', 'layout.set_sheen'), gpu)).toBe('cairo');
    expect(resolveBackend('auto', needs('three_d.sphere'), { ...gpu, opengl: false })).toBe('cairo');
    expect(resolveBackend('cairo', needs('three_d.sphere'), gpu)).toBe('cairo');
    expect(resolveBackend('opengl', needs(), { ...gpu, opengl: false })).toBe('opengl');
  });
});

describe('ways out of a failed render', () => {
  const context = { backend: 'cairo' as const, threeD: true, opengl: true, production: true };
  it('offers only what can work', () => {
    expect(recoveries([{ code: 'render.tex_missing', message: '' }], context)).toEqual(['builtin-formulas']);
    expect(recoveries([{ code: 'render.time_limit', message: '' }], context)).toEqual(['preview-quality', 'use-opengl', 'smaller-part']);
    expect(recoveries([{ code: 'render.time_limit', message: '' }], { ...context, threeD: false, production: false })).toEqual(['smaller-part']);
    expect(recoveries([{ code: 'render.time_limit', message: '' }], { ...context, threeD: false, production: false, part: true })).toEqual([]);
    expect(recoveries([{ code: 'render.opengl_unsupported', message: '' }], context)).toEqual(['use-cairo']);
    expect(recoveries([{ code: 'render.expression', message: '' }], context)).toEqual([]);
  });
});

describe('render progress text', () => {
  const progress = { percent: 45.2, completedAnimations: 13, totalAnimations: 31, etaSeconds: 32.1 };
  it('counts the animation that is being drawn', () => {
    expect(animationCount(job({ progress }))).toBe('Animation 14 / 31');
    expect(animationCount(job({ progress: { ...progress, completedAnimations: 31 } }))).toBe('Animation 31 / 31');
    expect(animationCount(job({ progress: { ...progress, totalAnimations: null } }))).toBe('Animation 14');
    expect(animationCount(job({ status: 'succeeded', progress }))).toBeNull();
    expect(timeLeft(job({ progress }))).toBe('about 0:33 left');
    expect(timeLeft(job({}))).toBeNull();
  });
  it('says what was not drawn again', () => {
    expect(reuseText(job({ status: 'succeeded', reused: 'visual' }))).toContain('Only sound and captions');
    expect(reuseText(job({ status: 'succeeded', progress: { ...progress, totalAnimations: 21, cacheReusedAnimations: 18 } })))
      .toBe('18 of 21 animations did not need drawing again.');
    expect(reuseText(job({ status: 'succeeded', progress }))).toBeNull();
  });
});
