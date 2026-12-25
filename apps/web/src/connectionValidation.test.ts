import { describe, expect, it } from 'vitest';
import { canConnect, connectable, isPortConnectionCompatible } from './connectionValidation';
import type { PortDefinition, StudioEdge, StudioNode } from './types';

const output = (capabilities?: string[]): PortDefinition => ({
  id: 'object', label: 'Object', type: 'mobject', required: false, multiple: false, capabilities,
});
const axesInput: PortDefinition = {
  id: 'axes', label: 'Axes', type: 'mobject', required: false, multiple: false,
  requiresCapabilities: ['coordinate_system'],
};

describe('isPortConnectionCompatible', () => {
  it('rejects a generic mobject at the function graph axes input', () => {
    expect(isPortConnectionCompatible(output(), axesInput)).toBe(false);
  });

  it('accepts an axes or number plane with the coordinate-system capability', () => {
    expect(isPortConnectionCompatible(output(['coordinate_system', 'two_dimensional_axes']), axesInput)).toBe(true);
  });

  it('keeps legacy generic mobject connections valid when no capability is required', () => {
    expect(isPortConnectionCompatible(output(), {
      id: 'object', label: 'Object', type: 'mobject', required: true, multiple: false,
    })).toBe(true);
  });
});

describe('connections offered in the properties panel', () => {
  const block = (id: string, inputs: PortDefinition[], outputs: PortDefinition[]): StudioNode => ({
    id, type: 'studio', position: { x: 0, y: 0 },
    data: { componentId: id, name: id, category: '', description: '', kind: '', parameters: {}, inputs, outputs },
  });
  const object: PortDefinition = { id: 'object', label: 'Object', type: 'mobject', required: true, multiple: false };
  const nodes = [
    block('axes', [], [output(['coordinate_system'])]), block('plane', [], [output(['coordinate_system'])]),
    block('circle', [], [output()]), block('graph', [axesInput], [output()]), block('group', [object], [output()]),
  ];
  const wire = (source: string, target: string, targetHandle: string): StudioEdge => ({ id: `${source}-${target}`, source, target, sourceHandle: 'object', targetHandle });
  const names = (edges: StudioEdge[], target: string, handle: string) => connectable(nodes, edges, target, handle).map((offer) => offer.node.id);

  it('offers only blocks whose output fits the input', () => {
    expect(names([], 'graph', 'axes')).toEqual(['axes', 'plane']);
    expect(canConnect(nodes, [], { source: 'circle', target: 'graph', sourceHandle: 'object', targetHandle: 'axes' })).toBe(false);
  });

  it('offers nothing for an input that is taken', () => {
    expect(names([wire('axes', 'graph', 'axes')], 'graph', 'axes')).toEqual([]);
  });

  it('never offers a block that depends on this one, or the block itself', () => {
    const chain = [...nodes, block('outer', [object], [output()])];
    const edges = [wire('group', 'outer', 'object')];
    expect(connectable(chain, edges, 'group', 'object').map((offer) => offer.node.id)).toEqual(['axes', 'plane', 'circle', 'graph']);
  });
});
