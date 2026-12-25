import { describe, expect, it } from 'vitest';
import { validationFocusTarget, withRelatedParameters } from './validationFocus';

describe('validationFocusTarget', () => {
  const nodes = [{ id: 'curve' }];
  const edges = [{ id: 'curve-animate', source: 'curve', target: 'animate' }];

  it('focuses the source node for node issues', () => {
    expect(validationFocusTarget({ nodeId: 'curve', edgeId: null }, nodes, edges)).toEqual({
      nodeId: 'curve', edgeId: null, focusNodeId: 'curve',
    });
  });

  it('selects the edge and focuses its source for edge issues', () => {
    expect(validationFocusTarget({ nodeId: null, edgeId: 'curve-animate' }, nodes, edges)).toEqual({
      nodeId: null, edgeId: 'curve-animate', focusNodeId: 'curve',
    });
  });

  it('leaves issues without a graph target non-clickable', () => {
    expect(validationFocusTarget({ nodeId: null, edgeId: null }, nodes, edges)).toBeNull();
  });
});

describe('parameters related to a finding', () => {
  it('points at the place, the size or the colour of the block', () => {
    const text = { text: 'a', x: 1, y: 2, font_size: 36, color: '#fff' };
    expect(withRelatedParameters({ code: 'twin.offscreen' }, text)).toEqual({ code: 'twin.offscreen', parameters: ['x', 'y'] });
    expect(withRelatedParameters({ code: 'visual.label_small' }, text).parameters).toEqual(['font_size']);
    expect(withRelatedParameters({ code: 'visual.label_low_contrast' }, text).parameters).toEqual(['color']);
  });

  it('keeps the parameters a message names, and names none it cannot know', () => {
    expect(withRelatedParameters({ code: 'twin.offscreen', parameters: ['buff'] }, { x: 1 }).parameters).toEqual(['buff']);
    expect(withRelatedParameters({ code: 'twin.offscreen' }, { text: 'a' })).toEqual({ code: 'twin.offscreen' });
    expect(withRelatedParameters({ code: 'graph.cycle' }, { x: 1 })).toEqual({ code: 'graph.cycle' });
  });
});
