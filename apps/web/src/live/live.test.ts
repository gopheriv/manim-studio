import { readFileSync } from 'node:fs';
import { describe, expect, it } from 'vitest';
import type { AudioClip, PortDefinition, ProjectDocument, StudioEdge, StudioNode } from '../types';
import { axesScale, rulerMarks } from './axes';
import { formatValue, parseExpression, rightSide, splitDefinition } from './expression';
import { ease, holdGraph, readLiveScene, trace, tracePosition, trackerValueAt } from './scene';
import { estimateWords, neighbourWord, snapTime, wordAt } from './words';

const example = JSON.parse(readFileSync(new URL('../../../../examples/calculus_a_moving_secant.json', import.meta.url), 'utf8')) as ProjectDocument;
const port: PortDefinition[] = [];
const nodes = example.graph.nodes.map((node) => ({
  id: node.id, type: 'studio', position: node.position,
  data: { componentId: node.componentId, name: node.id, category: '', description: '', kind: node.componentId.split('.')[1], parameters: node.parameters, inputs: port, outputs: port },
})) as StudioNode[];
const edges = example.graph.edges as StudioEdge[];

describe('live expressions', () => {
  const read = (source: string, env = {}) => parseExpression(source, ['t', 'h'], ['f'])?.({ t: 2, h: 0.5, ...env }, { f: (x) => x ** 2 });

  it('follows Python precedence', () => {
    expect(read('-t**2')).toBe(-4);
    expect(read('2**-1')).toBe(0.5);
    expect(read('2^3^2')).toBe(512);
    expect(read('1 - 2 - 3')).toBe(-4);
    expect(read('8/4/2')).toBe(1);
    expect(read('(f(t+h)-f(t))/h')).toBeCloseTo(4.5);
    expect(read('sin(pi/2) + abs(-1)')).toBeCloseTo(2);
    expect(read('1.5e2')).toBe(150);
  });

  it('refuses what it does not know instead of guessing', () => {
    for (const source of ['', 't +', '(t', 't)', 'x', 'f', 'window', 'constructor(t)', 'toString(1)', '__proto__', 't 2', '2 $ 3', 'f(t,h)', '1..2']) {
      expect(read(source), source).toBeUndefined();
    }
  });

  it('reads formulas the way the API reads them', () => {
    const { values, cases, limits } = JSON.parse(readFileSync(new URL('../../../../services/api/tests/written_formulas.json', import.meta.url), 'utf8')) as {
      values: Record<string, number>; cases: [string, number | null][]; limits: string[];
    };
    const known = Object.keys(values);
    for (const [source, expected] of cases) {
      const value = parseExpression(rightSide(source, known) ?? '', known)?.(values) ?? null;
      if (expected === null) expect(value, source).toBeNull();
      else expect(value, source).toBeCloseTo(expected, 9);
    }
    expect(cases.length).toBeGreaterThan(100);
    expect(limits.length).toBeGreaterThan(0);
  });

  it('reads letters written together without losing time on them', () => {
    expect(parseExpression('a'.repeat(199), ['a', 'aa', 'aaa'])).not.toBeNull();
    expect(parseExpression(`${'a'.repeat(198)}q`, ['a', 'aa', 'aaa'])).toBeNull();
    // `asin` is a function we do not have, not a*sin.
    expect(parseExpression('asin(a)', ['a'])).toBeNull();
  });

  it('splits names from bodies and prints true minus signs', () => {
    expect(splitDefinition('slope = (f(t+h)-f(t))/h')).toEqual({ name: 'slope', body: ' (f(t+h)-f(t))/h' });
    expect(splitDefinition('f(t)')).toEqual({ name: null, body: 'f(t)' });
    expect([formatValue(-0.001), formatValue(-1.5), formatValue(NaN)]).toEqual(['0.00', '−1.50', '…']);
  });
});

describe('live scene', () => {
  const live = readLiveScene(nodes, edges);

  it('reads the tracker, the secant and the curve of the moving secant example', () => {
    expect(live.trackers).toEqual([{ id: 'tracker', symbol: 't', name: 'tracker', lo: -3, hi: 3 }]);
    expect(live.secant).toMatchObject({ id: 'secant', trackerId: 'tracker', axesId: 'axes', delta: 0.75, color: '#ffb454' });
    expect(live.curve?.evaluate({ x: 3 })).toBe(9);
  });

  it('follows the tracker through its animation', () => {
    const at = (time: number) => trackerValueAt('tracker', time, nodes, edges, example.timeline);
    expect(at(0)).toBe(-2);
    expect(at(2.2)).toBe(-2);
    expect(at(3.7)).toBeCloseTo(0);
    expect(at(9)).toBe(2);
  });

  it('eases like the renderer', () => {
    expect([ease('smooth', 0), ease('smooth', 0.5), ease('smooth', 1)].map((value) => Number(value.toFixed(6)))).toEqual([0, 0.5, 1]);
    expect(ease('smooth', 0.25)).toBeCloseTo(0.07010, 4);
    expect(ease(undefined, 0.3)).toBe(0.3);
  });

  it('holds a tracker in a copy of the graph', () => {
    const held = holdGraph(example.graph, { tracker: 1.25 });
    const value = (graph: typeof held, id: string) => graph.nodes.find((node) => node.id === id)!.parameters;
    expect(value(held, 'tracker')).toEqual({ value: 1.25 });
    expect(value(held, 'animate_tracker')).toEqual({ target_value: 1.25 });
    expect(value(example.graph, 'tracker')).toEqual({ value: -2 });
    expect(holdGraph(example.graph, {})).toBe(example.graph);
  });

  it('draws gaps where a value does not exist', () => {
    const drawn = trace((time) => (time < 1 ? NaN : time), 4, 4);
    expect(drawn).toEqual({ path: 'M25.0 22.0L50.0 15.3L75.0 8.7L100.0 2.0', low: 1, high: 4 });
    expect(tracePosition({ low: 2, high: 2 }, 2)).toBe(12);
    expect(trace(() => NaN, 4).path).toBe('');
  });
});

describe('rulers', () => {
  it('uses the units of the axes, also after they were moved', () => {
    const scale = axesScale(nodes[0], undefined)!;
    expect(scale.toX(3)).toBeCloseTo(5);
    expect(scale.toY(3.5)).toBeCloseTo(0);
    expect(scale.fromX(scale.toX(1.2))).toBeCloseTo(1.2);
    const moved = axesScale(nodes[0], { transform: [2, 0, 0, 1, 1, 0] } as never)!;
    expect(moved.toX(3)).toBeCloseTo(11);
    expect(axesScale(nodes[0], { transform: [0, -1, 1, 0, 0, 0] } as never)).toBeNull();
    expect(axesScale(nodes[1])).toBeNull();
  });

  it('spaces labels for the room there is', () => {
    const labels = (from: number, to: number, pixels: number) => rulerMarks(from, to, pixels).map((mark) => mark.label).filter(Boolean);
    expect(labels(-4.27, 4.27, 580)).toEqual(['−4', '−3', '−2', '−1', '0', '1', '2', '3', '4']);
    expect(labels(-4.27, 4.27, 120)).toEqual(['−4', '−2', '0', '2', '4']);
    expect(labels(8, -2, 300)).toHaveLength(9);
    expect(labels(0, 0.5, 200)[0]).toBe('0.1');
    expect(rulerMarks(0, 0, 100)).toEqual([]);
  });
});

describe('spoken words', () => {
  const clip = { id: 'voice', label: 'Voice', kind: 'voiceover', assetId: 'a', start: 1, trimStart: 0, duration: 4, volume: 1, fadeIn: 0, fadeOut: 0, muted: false, captionText: 'This is the parabola. Watch it grow' } as AudioClip;

  it('shares the clip between its words in order', () => {
    const words = estimateWords(clip);
    expect(words.map((word) => word.text)).toEqual(['This', 'is', 'the', 'parabola', 'Watch', 'it', 'grow']);
    expect(words[0].start).toBe(1);
    expect(words.at(-1)!.end).toBeCloseTo(5);
    words.slice(1).forEach((word, index) => expect(word.start).toBeGreaterThanOrEqual(words[index].end));
    expect(words[4].start - words[3].end).toBeGreaterThan(0.1);
    expect(estimateWords({ ...clip, captionText: ' — ' })).toEqual([]);
  });

  it('puts no word in silence', () => {
    const words = estimateWords({ ...clip, start: 0, captionText: 'one two' }, [0, 0, 1, 1, 0, 0, 1, 1]);
    expect(words.map((word) => [word.start, word.end])).toEqual([[1, 2], [3, 4]]);
  });

  it('snaps to the nearest word or clip edge within reach', () => {
    const words = estimateWords({ ...clip, start: 0, captionText: 'one two' }, [0, 0, 1, 1, 0, 0, 1, 1]);
    const events = [{ id: 'a', nodeId: 'a', start: 0.5, duration: 0.5 }, { id: 'b', nodeId: 'b', start: 3.1, duration: 1 }];
    expect(snapTime(1.05, 0.1, words, events)).toEqual({ time: 1, word: 'one' });
    expect(snapTime(3.08, 0.1, words, events)).toEqual({ time: 3.1, word: null });
    expect(snapTime(3.08, 0.1, words, events, 'b')).toEqual({ time: 3, word: 'two' });
    expect(snapTime(2, 0.1, words, events)).toBeNull();
    expect(wordAt(words, 1.5)?.text).toBe('one');
    expect([neighbourWord(words, 1, 1)?.text, neighbourWord(words, 1, -1), neighbourWord(words, 2, -1)?.text]).toEqual(['two', null, 'one']);
  });
});
