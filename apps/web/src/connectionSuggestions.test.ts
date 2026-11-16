import { describe, expect, it } from 'vitest';
import { canLinkTo, compatiblePort, isNearAnyBlock, pendingLinkFor, showWithOptions, suggestBlocks, type PendingLink } from './connectionSuggestions';
import type { ComponentDefinition, PortDefinition, StudioNode } from './types';

const port = (id: string, type: string, extra: Partial<PortDefinition> = {}): PortDefinition => ({ id, label: id, type, required: false, multiple: false, ...extra });

function block(id: string, name: string, category: string, inputs: PortDefinition[], outputs: PortDefinition[], extra: Partial<ComponentDefinition> = {}): ComponentDefinition {
  return { id, version: '1.0.0', name, category, description: '', engine: 'manim_ce', kind: id, parameters: {}, inputs, outputs, tags: [], ...extra };
}

const object = port('object', 'mobject');
const axesOut = port('object', 'mobject', { capabilities: ['coordinate_system'] });
const axesIn = port('axes', 'mobject', { required: true, requiresCapabilities: ['coordinate_system'] });
const animation = port('animation', 'animation');

const circle = block('geometry.circle', 'Circle', 'Geometry', [], [object], { executionBehavior: 'object' });
const axes = block('geometry.axes', 'Axes', 'Geometry', [], [axesOut], { executionBehavior: 'object' });
const histogram = block('statistics.histogram', 'Histogram', 'Statistics & Data', [axesIn], [object], { executionBehavior: 'object' });
const create = block('animation.create', 'Create', 'Animation', [port('object', 'mobject', { required: true })], [animation], { executionBehavior: 'animation' });
const write = block('animation.write', 'Write', 'Animation', [port('object', 'mobject', { required: true })], [animation], { executionBehavior: 'animation' });
const fadeIn = block('animation.fade_in', 'Fade In', 'Animation', [port('object', 'mobject', { required: true })], [animation], { executionBehavior: 'animation' });
const rotate = block('animation.rotate', 'Rotate', 'Animation', [port('object', 'mobject', { required: true })], [animation], { executionBehavior: 'animation' });
const setFill = block('layout.set_fill', 'Set Fill', 'Layout & Styling', [port('object', 'mobject', { required: true })], [object], { executionBehavior: 'object' });
const sequence = block('control.sequence', 'Sequence', 'Control', [port('steps', 'animation', { required: true, multiple: true })], []);
const all = [circle, axes, histogram, rotate, setFill, sequence, fadeIn, write, create];

const from = (component: ComponentDefinition, handleId: string, handleType: 'source' | 'target'): PendingLink => {
  const node = { id: 'n1', type: 'studio', position: { x: 0, y: 0 }, data: { ...component, componentId: component.id } } as unknown as StudioNode;
  const link = pendingLinkFor(node, handleId, handleType);
  if (!link) throw new Error('no such handle');
  return link;
};

describe('pending links', () => {
  it('resolves a handle to its port, defaulting to "object"', () => {
    const node = { id: 'n1', data: { inputs: [], outputs: [object] } } as unknown as StudioNode;
    expect(pendingLinkFor(node, null, 'source')).toMatchObject({ nodeId: 'n1', handleId: 'object', handleType: 'source' });
    expect(pendingLinkFor(node, 'missing', 'source')).toBeNull();
    expect(pendingLinkFor(undefined, 'object', 'source')).toBeNull();
  });

  it('links outputs to inputs of the same type with the required capabilities', () => {
    const circleOut = from(circle, 'object', 'source');
    expect(canLinkTo(circleOut, create.inputs[0], 'target')).toBe(true);
    expect(canLinkTo(circleOut, axesIn, 'target')).toBe(false);
    expect(canLinkTo(from(axes, 'object', 'source'), axesIn, 'target')).toBe(true);
    expect(canLinkTo(circleOut, sequence.inputs[0], 'target')).toBe(false);
    // Never output to output.
    expect(canLinkTo(circleOut, object, 'source')).toBe(false);
    // Dragging back from an input finds outputs that satisfy it.
    const needsAxes = from(histogram, 'axes', 'target');
    expect(canLinkTo(needsAxes, axesOut, 'source')).toBe(true);
    expect(canLinkTo(needsAxes, object, 'source')).toBe(false);
  });
});

describe('empty-canvas drops', () => {
  const blocks = [{ left: 100, top: 100, right: 300, bottom: 220 }];

  it('treats a wire released on or beside a block as a connection attempt', () => {
    // A port sits on the block's left edge, half outside it.
    expect(isNearAnyBlock({ x: 100, y: 160 }, blocks)).toBe(true);
    expect(isNearAnyBlock({ x: 94, y: 160 }, blocks)).toBe(true);
    expect(isNearAnyBlock({ x: 200, y: 150 }, blocks)).toBe(true);
    expect(isNearAnyBlock({ x: 312, y: 228 }, blocks)).toBe(true);
  });

  it('treats a wire released clear of every block as empty canvas', () => {
    expect(isNearAnyBlock({ x: 60, y: 160 }, blocks)).toBe(false);
    expect(isNearAnyBlock({ x: 200, y: 260 }, blocks)).toBe(false);
    expect(isNearAnyBlock({ x: 200, y: 150 }, [])).toBe(false);
  });
});

describe('suggestions', () => {
  it('offers Create, Write and Fade In first for a visual output, then other animations, then the rest', () => {
    const names = suggestBlocks(all, from(circle, 'object', 'source')).map((item) => item.component.name);
    expect(names).toEqual(['Create', 'Write', 'Fade In', 'Rotate', 'Set Fill']);
  });

  it('offers only blocks whose output satisfies a dragged input', () => {
    const suggestions = suggestBlocks(all, from(histogram, 'axes', 'target'));
    expect(suggestions.map((item) => item.component.name)).toEqual(['Axes']);
    expect(suggestions[0].port.id).toBe('object');
  });

  it('filters by typed words and respects the limit', () => {
    const circleOut = from(circle, 'object', 'source');
    expect(suggestBlocks(all, circleOut, 'fade').map((item) => item.component.name)).toEqual(['Fade In']);
    expect(suggestBlocks(all, circleOut, 'layout fill').map((item) => item.component.name)).toEqual(['Set Fill']);
    expect(suggestBlocks(all, circleOut, 'zzz')).toEqual([]);
    expect(suggestBlocks(all, circleOut, '', 2)).toHaveLength(2);
  });

  it('finds the port a block would be connected through', () => {
    expect(compatiblePort(create, from(circle, 'object', 'source'))?.id).toBe('object');
    expect(compatiblePort(sequence, from(create, 'animation', 'source'))?.id).toBe('steps');
    expect(compatiblePort(sequence, from(circle, 'object', 'source'))).toBeUndefined();
  });

  it('writes text and creates shapes', () => {
    expect(showWithOptions(all, 'Text').map((item) => item.name)).toEqual(['Write', 'Fade In', 'Create']);
    expect(showWithOptions(all, 'Geometry').map((item) => item.name)).toEqual(['Create', 'Write', 'Fade In']);
    expect(showWithOptions([circle], 'Geometry')).toEqual([]);
  });
});
