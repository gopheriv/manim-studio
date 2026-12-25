import { describe, expect, it } from 'vitest';
import type { StudioEdge, StudioNode, TimelineEvent } from '../types';
import { activeSpans, activeState } from './active';

const object = (id: string, componentId = 'geometry.circle', inputs: Array<[string, boolean]> = []) => ({ id, position: { x: 0, y: 0 }, type: 'studio', data: {
  componentId, name: id, category: 'Geometry', kind: componentId.split('.')[1], executionBehavior: 'object', parameters: {}, outputs: [], inputs: inputs.map(([port, multiple]) => ({ id: port, label: port, type: 'mobject', multiple })),
} }) as unknown as StudioNode;
const animation = (id: string, kind: string, ports = ['object']) => ({ id, position: { x: 0, y: 0 }, type: 'studio', data: {
  componentId: `animation.${kind}`, name: id, category: 'Animation', kind, executionBehavior: 'animation', parameters: {}, outputs: [], inputs: ports.map((port) => ({ id: port, label: port, type: 'mobject' })),
} }) as unknown as StudioNode;
const wire = (source: string, target: string, port = 'object'): StudioEdge => ({ id: `${source}-${target}`, source, target, sourceHandle: 'object', targetHandle: port });
const at = (nodeId: string, start: number, duration = 1) => ({ id: `t-${nodeId}`, nodeId, start, duration, easing: 'linear' }) as TimelineEvent;
const read = (nodes: StudioNode[], edges: StudioEdge[], timeline: TimelineEvent[]) => {
  const spans = activeSpans(nodes, edges, timeline);
  return (id: string, time: number) => activeState(spans.get(id), time);
};

describe('blocks at the playhead', () => {
  it('follows an object from its first animation to its last', () => {
    const state = read([object('c'), animation('in', 'create'), animation('out', 'fade_out')], [wire('c', 'in'), wire('c', 'out')], [at('in', 1), at('out', 4)]);
    expect([0, 1, 3, 4.5, 5].map((time) => state('c', time))).toEqual(['', 'shown', 'shown', 'shown', '']);
    expect([0, 1.5, 2].map((time) => state('in', time))).toEqual(['', 'runs', '']);
  });

  it('counts an object as there from the start when nothing brings it in', () => {
    const state = read([object('c'), object('idle'), animation('move', 'shift')], [wire('c', 'move')], [at('move', 2)]);
    expect(state('c', 0)).toBe('shown');
    expect(state('idle', 2)).toBe('');
  });

  it('shows the members of a group and the block a layout block changes, but not what a frame is drawn around', () => {
    const nodes = [object('a'), object('b'), object('edge', 'layout.to_edge', [['object', false]]), object('group', 'geometry.group', [['objects', true]]), object('frame', 'geometry.surrounding_rectangle', [['object', false]]), animation('in', 'create'), animation('box', 'create')];
    const edges = [wire('b', 'edge'), wire('edge', 'group', 'objects'), wire('group', 'in'), wire('a', 'frame'), wire('frame', 'box')];
    const state = read(nodes, edges, [at('in', 0), at('box', 0)]);
    expect(['group', 'edge', 'b', 'frame', 'a'].map((id) => state(id, 2))).toEqual(['shown', 'shown', 'shown', 'shown', '']);
  });

  it('hands over to the target of a replacement, and not to the one of a plain transform', () => {
    const nodes = (kind: string) => [object('a'), object('b'), animation('in', 'create'), animation('swap', kind, ['object', 'target'])];
    const edges = [wire('a', 'in'), wire('a', 'swap'), wire('b', 'swap', 'target')];
    const timeline = [at('in', 0), at('swap', 2)];
    const replaced = read(nodes('replacement_transform'), edges, timeline);
    expect([replaced('a', 3.5), replaced('b', 3.5), replaced('b', 1)]).toEqual(['', 'shown', '']);
    const changed = read(nodes('transform'), edges, timeline);
    expect([changed('a', 3.5), changed('b', 3.5)]).toEqual(['shown', '']);
  });

  it('leaves muted blocks out', () => {
    const muted = animation('in', 'create'); muted.data.bypass = 'mute';
    expect(read([object('c'), muted], [wire('c', 'in')], [at('in', 0)])('in', 0.5)).toBe('');
  });
});
