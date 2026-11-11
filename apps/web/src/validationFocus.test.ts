import { describe, expect, it } from 'vitest';
import { validationFocusTarget } from './validationFocus';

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
