import { beforeEach, describe, expect, it } from 'vitest';
import { bindableKeys, expressionProblem, followBinding, followEdges, likelyProperty, possibleSources, remapBindings } from './bindings';
import { bypassedNodes } from './bypass';
import { toProjectDocument, useStudio } from './store';
import type { ComponentDefinition } from './types';
import { isValidProjectGraph } from './workspace/projectValidation';

const block = (id: string, output: string, parameters: ComponentDefinition['parameters']): ComponentDefinition => ({
  id, version: '1.0.0', name: id, category: 'Test', description: '', engine: 'manim', kind: id, executionBehavior: 'object', parameters,
  inputs: [], outputs: [{ id: output === 'tracker' ? 'tracker' : 'object', label: output, type: output }],
} as unknown as ComponentDefinition);
const tracker = block('tracker', 'tracker', { value: { type: 'number', default: 0 } });
const circle = block('circle', 'mobject', { radius: { type: 'number', default: 1 }, color: { type: 'color', default: '#58a6ff' } });
const studio = () => useStudio.getState();
const nodeOf = (id: string) => studio().nodes.find((node) => node.id === id)!;
const radius = circle.parameters.radius;

function twoBlocks() {
  const t = studio().addNode(tracker, { x: 0, y: 0 });
  const c = studio().addNode(circle, { x: 200, y: 0 });
  studio().changeBlocks(new Map([[c, { bindings: { radius: followBinding(nodeOf(t), 'radius', radius, 1) } }]]));
  return { t, c };
}

describe('parameters that follow other blocks', () => {
  beforeEach(() => {
    useStudio.setState({ nodes: [], edges: [], timeline: [], chapters: [], historyPast: [], historyFuture: [], clipboard: null, project: null, components: [tracker, circle] });
  });

  it('reads only plain arithmetic over the named values', () => {
    expect(expressionProblem('1 + 0.5*sin(t)', ['t'])).toBeNull();
    expect(expressionProblem('t^2', ['t'])).toBeNull();
    expect(expressionProblem('1e3*t', ['t'])).toBeNull();
    expect(expressionProblem('t + z', ['t'])).toContain('z is not one of');
    expect(expressionProblem('t +', ['t'])).toContain('Finish');
    expect(expressionProblem('alert(1)', ['t'])).toContain('alert');
  });

  it('knows the coordinates of a point and the property a parameter most likely wants', () => {
    expect(bindableKeys(['start[0]', 'start[1]', 'color'], 'start')).toEqual(['start[0]', 'start[1]']);
    expect(bindableKeys(undefined, 'start')).toEqual([]);
    expect(['x', 'end[1]', 'radius', 'line_height'].map(likelyProperty)).toEqual(['x', 'y', 'width', 'height']);
  });

  it('saves the binding, draws its link and undoes it in one step', () => {
    const { t, c } = twoBlocks();
    const saved = toProjectDocument(studio()).graph;
    expect(saved.nodes[1].bindings).toEqual({ radius: { expression: 't', sources: { t: { nodeId: t, property: 'value' } } } });
    expect(saved.nodes[0]).not.toHaveProperty('bindings');
    expect(saved.edges).toEqual([]);
    expect(isValidProjectGraph(saved)).toBe(true);
    expect(followEdges(studio().nodes)).toMatchObject([{ source: t, target: c }]);
    studio().undo();
    expect(nodeOf(c).data.bindings).toBeUndefined();
  });

  it('makes a tracker and the binding to it one undo step', () => {
    const c = studio().addNode(circle, { x: 0, y: 0 });
    studio().insertBlock(tracker, { x: 0, y: 0 }, { select: false, follow: (made) => ({ nodeId: c, bindings: { radius: followBinding(made, 'radius', radius, 1) } }) });
    expect(nodeOf(c).data.bindings?.radius.expression).toBe('t');
    studio().undo();
    expect(studio().nodes).toHaveLength(1);
    expect(nodeOf(c).data.bindings).toBeUndefined();
  });

  it('gives the parameter its own value back when the source is removed', () => {
    const { t, c } = twoBlocks();
    studio().removeNodes([t]);
    expect(nodeOf(c).data.bindings).toBeUndefined();
    expect(nodeOf(c).data.parameters.radius).toBe(1);
  });

  it('copies follow the copied source, or the original one when only the block was copied', () => {
    const { t, c } = twoBlocks();
    studio().duplicateNodes([c]);
    expect(studio().nodes.at(-1)!.data.bindings?.radius.sources.t.nodeId).toBe(t);
    studio().duplicateNodes([t, c]);
    const [copyT, copyC] = studio().nodes.slice(-2);
    expect(copyC.data.bindings?.radius.sources.t.nodeId).toBe(copyT.id);
    expect(copyT.id).not.toBe(t);
    expect(remapBindings(nodeOf(c).data.bindings, new Map(), false)).toBeUndefined();
  });

  it('offers no block that depends on this one', () => {
    const { t, c } = twoBlocks();
    const second = studio().addNode(circle, { x: 0, y: 0 });
    studio().changeBlocks(new Map([[second, { bindings: { radius: followBinding(nodeOf(c), 'radius', radius, 1) } }]]));
    expect(possibleSources(nodeOf(c), studio().nodes, [])).toEqual([nodeOf(t)]);
    expect(possibleSources(nodeOf(second), studio().nodes, []).map((node) => node.id)).toEqual([t, c]);
  });

  it('leaves a block out when the value it follows is muted', () => {
    const { t, c } = twoBlocks();
    studio().setBypass([t], 'mute');
    expect([...bypassedNodes(studio().nodes, [])].sort()).toEqual([t, c].sort());
    studio().setBypass([t], null);
    studio().setBypass([c], 'solo');
    expect([...bypassedNodes(studio().nodes, [])]).toEqual([]);
  });

  it('rejects a file with a broken binding or placement', () => {
    const graph = (extra: object) => ({ nodes: [{ id: 'a', componentId: 'circle', ...extra }] });
    expect(isValidProjectGraph(graph({ bindings: { radius: { expression: 't', sources: { t: { nodeId: 'x', property: 'value' } } } }, placement: { position: [1, 2] } }))).toBe(true);
    expect(isValidProjectGraph(graph({ bindings: { radius: { sources: {} } } }))).toBe(false);
    expect(isValidProjectGraph(graph({ bindings: { radius: { expression: 't', sources: { t: 3 } } } }))).toBe(false);
    expect(isValidProjectGraph(graph({ placement: { position: [1] } }))).toBe(false);
    expect(isValidProjectGraph(graph({ placement: { scale: 0 } }))).toBe(false);
  });
});
