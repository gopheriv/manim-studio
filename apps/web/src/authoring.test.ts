import { beforeEach, describe, expect, it } from 'vitest';
import { cursorAfter, placeBeside, planTime, rankBlocks, smartLinks, staggerAll, staggerOnce } from './authoring';
import { matchesSaved, matchesWords, parseLibrary, passesFilters, searchAdvice, withPin, withRecent, type BlockFilter } from './blockLibrary';
import { bypassedNodes } from './bypass';
import { walkTo } from './hooks/useProblemWalk';
import { findHealth, problemFocus, providerFor, sceneStart } from './sceneHealth';
import { toProjectDocument, useStudio } from './store';
import { tidyGraph } from './tidyGraph';
import type { Chapter, ComponentDefinition, PortDefinition, TimelineEvent, ValidationIssue } from './types';

const port = (id: string, type: string, extra: Partial<PortDefinition> = {}): PortDefinition => ({ id, label: id, type, required: false, multiple: false, ...extra });
const block = (id: string, behavior: 'object' | 'animation', inputs: PortDefinition[], outputs: PortDefinition[], extra: Partial<ComponentDefinition> = {}): ComponentDefinition =>
  ({ id, version: '1.0.0', name: id.split('.')[1], category: behavior === 'animation' ? 'Animation' : 'Geometry', description: '', engine: 'manim_ce', kind: id.replace('.', '_'), executionBehavior: behavior, parameters: {}, inputs, outputs, tags: [], ...extra });
const object = port('object', 'mobject');
const needed = port('object', 'mobject', { required: true });
const move = port('animation', 'animation', { capabilities: ['groupable_animation'] });
const circle = block('geometry.circle', 'object', [], [object], { capabilities: { dimension: '2d', requiresTex: false, opengl: true, stageEditable: true } });
const formula = block('typography.formula', 'object', [], [object], { capabilities: { dimension: '2d', requiresTex: true, opengl: true } });
const sphere = block('three_d.sphere', 'object', [], [object], { capabilities: { dimension: '3d', requiresTex: false, opengl: true, costHint: 'heavy' } });
const axes = block('geometry.axes', 'object', [], [port('object', 'mobject', { capabilities: ['coordinate_system'] })]);
const curve = block('geometry.function_graph', 'object', [port('axes', 'mobject', { required: true, requiresCapabilities: ['coordinate_system'] })], [object]);
const tracker = block('reactive.scalar_tracker', 'object', [], [port('tracker', 'tracker')]);
const create = block('animation.create', 'animation', [needed], [move]);
const fadeIn = block('animation.fade_in', 'animation', [needed], [move]);
const shift = block('animation.shift', 'animation', [needed], [move]);
const transform = block('animation.replacement_transform', 'animation', [needed, port('target', 'mobject', { required: true })], [move]);
const together = block('animation.succession', 'animation', [port('steps', 'animation', { required: true, multiple: true, requiresCapabilities: ['groupable_animation'] })], [move]);
const all = [circle, formula, sphere, axes, curve, tracker, create, fadeIn, shift, transform, together];
const studio = () => useStudio.getState();
const nodeOf = (id: string) => studio().nodes.find((node) => node.id === id)!;
const add = (component: ComponentDefinition, onto: string[] = [], playhead = 0) => {
  const state = studio();
  const links = smartLinks(component, onto.map(nodeOf), state.nodes, state.edges);
  return state.insertBlock(component, placeBeside(component, links, state) ?? { x: 0, y: 0 }, { links, ...planTime(component, links, state, playhead) });
};
const eventOf = (id: string) => studio().timeline.find((event) => event.nodeId === id)!;

beforeEach(() => {
  useStudio.setState({ nodes: [], edges: [], timeline: [], chapters: [], project: null, dirty: false, selectedNodeId: null, components: all, historyPast: [], historyFuture: [], clipboard: null, pasteCount: 0 });
});

describe('adding to a selection', () => {
  it('wires, places and schedules an animation as one undo step', () => {
    const shape = add(circle);
    const steps = studio().historyPast.length;
    const show = add(create, [shape]);
    expect(studio().historyPast.length).toBe(steps + 1);
    expect(studio().edges).toMatchObject([{ source: shape, sourceHandle: 'object', target: show, targetHandle: 'object' }]);
    expect(nodeOf(show).position.x).toBeGreaterThan(nodeOf(shape).position.x + 172);
    expect(eventOf(show)).toMatchObject({ start: 0, duration: 1 });
    studio().undo();
    expect([studio().nodes.length, studio().edges.length, studio().timeline.length]).toEqual([1, 0, 0]);
  });

  it('starts after what already animates the object, or at a later time cursor', () => {
    const shape = add(circle);
    add(create, [shape]);
    expect(eventOf(add(shift, [shape])).start).toBe(1);
    expect(eventOf(add(shift, [shape], 5.0049)).start).toBe(5);
    expect(eventOf(add(shift, [shape], 2)).start).toBe(6);
    // A new object at an unmoved cursor follows the scene, and at a moved one it starts there.
    const other = add(formula);
    expect(eventOf(add(create, [other])).start).toBe(7);
    const third = add(circle);
    expect(eventOf(add(create, [third], 3)).start).toBe(3);
  });

  it('fills each input once, feeds a waiting input backwards, and leaves unrelated blocks alone', () => {
    const [one, two] = [add(circle), add(formula)];
    expect(smartLinks(transform, [nodeOf(one), nodeOf(two)], studio().nodes, studio().edges).map((link) => [link.nodeId, link.portId])).toEqual([[one, 'object'], [two, 'target']]);
    const graph = add(curve);
    expect(smartLinks(axes, [nodeOf(graph)], studio().nodes, studio().edges)).toEqual([{ nodeId: graph, handleId: 'axes', handleType: 'target', portId: 'object' }]);
    expect(smartLinks(circle, [nodeOf(one)], studio().nodes, studio().edges)).toEqual([]);
    expect(smartLinks(curve, [nodeOf(one)], studio().nodes, studio().edges)).toEqual([]);
  });

  it('puts a group in the place of its animations', () => {
    const shape = add(circle);
    const steps = [add(create, [shape]), add(shift, [shape])];
    const group = add(together, steps);
    expect(studio().timeline).toHaveLength(1);
    expect(eventOf(group)).toMatchObject({ start: 0, duration: 2 });
  });

  it('lists what fits the selection first', () => {
    const shape = add(circle);
    const names = (query: string, ids: string[]) => rankBlocks(all, query, ids.map(nodeOf), studio(), { recent: ['animation.shift'], pinned: [] }).map((item) => item.component.id);
    expect(names('', [shape]).slice(0, 3)).toEqual(['animation.create', 'animation.fade_in', 'animation.shift']);
    expect(names('', [])[0]).toBe('animation.shift');
    expect(names('sph', [shape])).toEqual(['three_d.sphere']);
  });
});

describe('overlapping animations', () => {
  const events: TimelineEvent[] = [['a', 0, 2], ['b', 1, 1], ['c', 2, 1]].map(([id, start, duration]) => ({ id: String(id), nodeId: String(id), start: Number(start), duration: Number(duration), easing: 'linear' }));
  const clash = (later: string, earlier: string): ValidationIssue => ({ code: 'timeline.resource_conflict', message: '', nodeId: later, eventId: later, relatedEventId: earlier });

  it('moves the later one and what follows', () => {
    expect(staggerOnce(events, [clash('b', 'a')]).map((event) => event.start)).toEqual([0, 2, 3]);
  });

  it('repeats until the check is clean, and gives up when moving does not help', async () => {
    const check = async (now: TimelineEvent[]) => now[1].start < 2 ? [clash('b', 'a')] : now[2].start < now[1].start + 1 ? [clash('c', 'b')] : [];
    expect((await staggerAll(events, [clash('b', 'a')], check))!.map((event) => event.start)).toEqual([0, 2, 3]);
    expect(await staggerAll(events, [clash('b', 'a')], async () => [clash('b', 'a')])).toBeNull();
  });
});

describe('muted and solo blocks', () => {
  it('follow the same rules as the API and stay in the project', () => {
    const [frame, dot] = [add(axes), add(circle)];
    const graph = add(curve, [frame]);
    const [showGraph, showDot] = [add(create, [graph]), add(create, [dot])];
    const out = () => bypassedNodes(studio().nodes, studio().edges);
    expect(out().size).toBe(0);
    studio().setBypass([frame], 'mute');
    expect([...out()].sort()).toEqual([frame, graph, showGraph].sort());
    expect(toProjectDocument(studio()).graph.nodes.find((node) => node.id === frame)?.bypass).toBe('mute');
    studio().setBypass([frame], null);
    expect(toProjectDocument(studio()).graph.nodes.some((node) => 'bypass' in node)).toBe(false);
    studio().setBypass([graph], 'solo');
    expect([...out()].sort()).toEqual([dot, showDot].sort());
    studio().undo();
    expect(out().size).toBe(0);
  });

  it('are copied with their wires and the times between their animations', () => {
    const shape = add(circle);
    const [show, later] = [add(create, [shape]), add(shift, [shape], 3)];
    studio().setBypass([later], 'mute');
    studio().duplicateNodes([shape, show, later]);
    const copies = studio().nodes.slice(3);
    expect(copies.map((node) => node.data.bypass)).toEqual([undefined, undefined, 'mute']);
    expect(studio().edges.slice(2).map((edge) => [edge.source, edge.target])).toEqual([[copies[0].id, copies[1].id], [copies[0].id, copies[2].id]]);
    expect(studio().timeline.slice(2).map((event) => event.start)).toEqual([4, 7]);
  });
});

describe('the scene check', () => {
  const renderer = { backend: 'cairo' as const, opengl: true, tex: false, formulas: 'latex' as const };
  const health = (issues: ValidationIssue[] = [], needs = {}) => findHealth({ nodes: studio().nodes, edges: studio().edges, timeline: studio().timeline, components: all, issues, renderer,
    requirements: { needs3d: false, needsMovingCamera: false, needsTex: false, texNodeIds: [], unsupportedOpenglNodeIds: [], ...needs } });

  it('is quiet about a finished scene', () => {
    add(create, [add(circle)]);
    expect(health()).toEqual([]);
  });

  it('names what is missing, most serious first, each with a fix', () => {
    const shape = add(circle);
    const show = add(create);
    studio().setTimeline([]);
    expect(health().map((item) => [item.level, item.key, item.fixes.map(({ fix }) => fix.kind)])).toEqual([
      ['bad', `port:${show}:object`, ['connect', 'port']], ['bad', `time:${show}`, ['schedule', 'schedule']], ['warn', `orphan:${shape}`, ['show', 'show']]]);
  });

  it('offers the wire when only one block fits', () => {
    const frame = add(axes);
    add(create, [frame]);
    const graph = add(curve);
    const [item] = health();
    expect(item.fixes.map(({ label }) => label)).toEqual(['Connect axes', 'Jump to port']);
    expect(item.fixes[0].fix).toEqual({ kind: 'connect', from: frame, sourceHandle: 'object', to: graph, targetHandle: 'axes' });
  });

  it('reports clashes once, LaTeX that is missing, slow 3D and what is muted', () => {
    const [text, ball] = [add(formula), add(sphere)];
    const [first, second] = [add(create, [text]), add(create, [ball])];
    const clash = { code: 'timeline.resource_conflict', message: 'These events overlap on x.y.', nodeId: second, eventId: eventOf(second).id, relatedEventId: eventOf(first).id, start: 1 };
    const found = health([clash, clash, { code: 'port.required', message: 'again' }], { needs3d: true, texNodeIds: [text] });
    expect(found.map((item) => item.key)).toEqual([`clash:${[clash.eventId, clash.relatedEventId].sort().join(':')}`, 'tex', 'slow']);
    expect(found[0].text).toBe('create and create change the same thing at 1.00 s.');
    studio().setBypass([ball], 'mute');
    expect(health([], { needs3d: false }).map((item) => [item.key, item.text])).toEqual([['bypass', '2 blocks are muted and left out of the video.']]);
  });
});

describe('going from problem to problem in a large scene', () => {
  const renderer = { backend: 'cairo' as const, opengl: true, tex: true, formulas: 'latex' as const };
  /** Two chapters, each with an open input, an animation without a time, an object nobody shows and a clash. The first also has a muted branch. */
  function lesson() {
    const ids: Record<string, string> = {};
    for (const part of ['b', 'a']) {
      ids[`${part}Shape`] = add(circle);
      ids[`${part}Show`] = add(create, [ids[`${part}Shape`]]);
      ids[`${part}Move`] = add(shift, [ids[`${part}Shape`]]);
      ids[`${part}Curve`] = add(curve);
      ids[`${part}Late`] = add(fadeIn, [ids[`${part}Shape`]]);
      ids[`${part}Spare`] = add(circle);
    }
    ids.mutedCurve = add(curve);
    ids.mutedShow = add(create, [ids.mutedCurve]);
    studio().setBypass([ids.mutedCurve], 'mute');
    studio().setTimeline(studio().timeline.filter((event) => ![ids.aLate, ids.bLate].includes(event.nodeId)));
    const own = (part: string) => Object.entries(ids).filter(([name]) => name.startsWith(part)).map(([, id]) => id);
    const chapters: Chapter[] = [{ id: 'one', name: 'One', color: '#7ea6cf', nodeIds: [...own('a'), ids.mutedCurve, ids.mutedShow] }, { id: 'two', name: 'Two', color: '#c9a06a', nodeIds: own('b') }];
    const clash = (part: string) => ({ code: 'timeline.resource_conflict', message: '', nodeId: ids[`${part}Move`], eventId: eventOf(ids[`${part}Move`]).id, relatedEventId: eventOf(ids[`${part}Show`]).id, start: 3 });
    const { nodes, edges, timeline } = studio();
    return { ids, chapters, items: findHealth({ nodes, edges, timeline, chapters, components: all, issues: [clash('b'), clash('a')], requirements: null, renderer }) };
  }

  it('goes chapter by chapter, what stops a render first, and leaves muted blocks alone', () => {
    const { ids, items } = lesson();
    const kinds = items.map((item) => [item.level, item.chapter, item.key.split(':')[0]]);
    const stops = (chapter: string) => [['bad', chapter, 'port'], ['bad', chapter, 'clash'], ['bad', chapter, 'time']];
    expect(kinds.slice(0, 6)).toEqual([...stops('One'), ...stops('Two')]);
    // An object that is not used is only pointed out: it never stops a render.
    expect(items.filter((item) => item.key.startsWith('orphan')).every((item) => item.level === 'warn')).toBe(true);
    expect(items.some((item) => item.nodeId === ids.mutedCurve || item.nodeId === ids.mutedShow)).toBe(false);
    expect(items.at(-1)).toMatchObject({ key: 'bypass', level: 'note' });
  });

  it('shows the empty input, the moment of a clash, or the block', () => {
    const { ids, items } = lesson();
    expect(problemFocus(items[0])).toMatchObject({ code: 'port.required', nodeId: ids.aCurve, portId: 'axes' });
    expect(problemFocus(items[1])).toMatchObject({ code: 'timeline.resource_conflict', nodeId: ids.aMove, eventId: eventOf(ids.aMove).id, start: 3 });
    expect(problemFocus(items[2])).toMatchObject({ code: 'scene.check', nodeId: ids.aLate });
    expect(problemFocus(items.at(-1)!)).toBeNull();
  });

  it('starts at the first point, goes round, and stays in place when a point was put right', () => {
    const { items } = lesson();
    expect(walkTo(items, null, 1)).toBe(0);
    expect(walkTo(items, null, -1)).toBe(items.length - 1);
    expect(walkTo(items, { key: items[0].key, index: 0 }, 1)).toBe(1);
    expect(walkTo(items, { key: items.at(-1)!.key, index: items.length - 1 }, 1)).toBe(0);
    const left = items.filter((_, index) => index !== 2);
    expect(left[walkTo(left, { key: items[2].key, index: 2 }, 1)].key).toBe(items[3].key);
    expect(walkTo([], null, 1)).toBe(-1);
  });
});

describe('the block library', () => {
  const library = withPin(withRecent(withRecent({ recent: [], pinned: [] }, 'geometry.circle'), 'three_d.sphere'), 'typography.formula');
  const names = (...filters: BlockFilter[]) => all.filter((component) => passesFilters(component, new Set(filters), library)).map((component) => component.id);
  it('filters by what a block needs, and by use', () => {
    expect(names('2d')).toEqual(['geometry.circle', 'typography.formula']);
    expect(names('2d', 'no-tex')).toEqual(['geometry.circle']);
    expect(names('3d')).toEqual(['three_d.sphere']);
    expect(names('interactive')).toEqual(['geometry.circle', 'reactive.scalar_tracker']);
    expect(names('recent')).toEqual(['geometry.circle', 'three_d.sphere']);
    expect(names('pinned')).toEqual(['typography.formula']);
  });
  it('keeps a short list and survives damaged storage', () => {
    expect(withRecent(library, 'geometry.circle').recent).toEqual(['geometry.circle', 'three_d.sphere']);
    expect(withPin(library, 'typography.formula').pinned).toEqual([]);
    expect(parseLibrary('{"recent":["a","a",3],"pinned":null}')).toEqual({ recent: ['a'], pinned: [] });
    expect(parseLibrary('{')).toEqual({ recent: [], pinned: [] });
  });
});

describe('tidy layout', () => {
  it('goes left to right, keeps chapters apart in playing order, and is repeatable', () => {
    const frame = add(axes);
    const graph = add(curve, [frame]);
    const showFrame = add(create, [frame]);
    const showGraph = add(create, [graph]);
    const dot = add(circle);
    const showDot = add(create, [dot]);
    const chapters: Chapter[] = [{ id: 'late', name: 'Late', color: '#7ea6cf', nodeIds: [dot, showDot] }, { id: 'early', name: 'Early', color: '#c9a06a', nodeIds: [frame, graph, showFrame, showGraph] }];
    const { nodes, edges, timeline } = studio();
    const place = tidyGraph(nodes, edges, chapters, timeline);
    expect(place.get(frame)!.x).toBeLessThan(place.get(graph)!.x);
    expect(place.get(graph)!.x).toBeLessThan(place.get(showGraph)!.x);
    expect(place.get(showFrame)!.x).toBe(place.get(showGraph)!.x);
    // The later chapter is below the earlier one or in the next row, never among its blocks.
    const first = [frame, graph, showFrame, showGraph].map((id) => place.get(id)!);
    expect(place.get(dot)!.y > Math.max(...first.map((at) => at.y)) + 54 || place.get(dot)!.x > Math.max(...first.map((at) => at.x)) + 118).toBe(true);
    expect(tidyGraph([...nodes].reverse(), [...edges].reverse(), chapters, [...timeline].reverse())).toEqual(place);
    const boxes = nodes.map((node) => place.get(node.id)!);
    for (const [index, box] of boxes.entries()) for (const other of boxes.slice(index + 1)) expect(Math.abs(box.x - other.x) >= 172 || Math.abs(box.y - other.y) >= 54).toBe(true);
    const steps = studio().historyPast.length;
    studio().moveNodes(place);
    expect(studio().historyPast.length).toBe(steps + 1);
    studio().moveNodes(tidyGraph(studio().nodes, edges, chapters, timeline));
    expect(studio().historyPast.length).toBe(steps + 1);
  });

  it('untangles wires that cross', () => {
    const [a, b] = [add(circle), add(circle)];
    const [showB, showA] = [add(create, [b]), add(create, [a])];
    const { nodes, edges, timeline } = studio();
    const place = tidyGraph(nodes, edges, [], timeline);
    expect(Math.sign(place.get(a)!.y - place.get(b)!.y)).toBe(Math.sign(place.get(showA)!.y - place.get(showB)!.y));
  });
});

describe('searching the blocks a user saved', () => {
  const card = { name: 'Title card', description: 'Opens a lesson', tags: ['intro'] };

  it('finds them by name, description or tag, with every word needed', () => {
    expect(matchesSaved(card, ['title'])).toBe(true);
    expect(matchesSaved(card, ['lesson', 'intro'])).toBe(true);
    expect(matchesSaved(card, ['title', 'circle'])).toBe(false);
  });
});

describe('the first steps of an empty scene', () => {
  const readiness = () => {
    const { nodes, edges, timeline } = studio();
    return findHealth({ nodes, edges, timeline, components: all, issues: [], requirements: null, renderer: { backend: 'cairo', opengl: false, tex: true, formulas: 'latex' } });
  };
  const start = () => sceneStart(studio().nodes, studio().edges, studio().timeline, readiness());

  it('asks for a block, then for what the block needs, then to show it', () => {
    expect(start()).toMatchObject({ label: 'Add a block' });
    const graph = add(curve);
    expect(start()).toMatchObject({ title: 'function_graph needs axes', label: 'Add axes', fix: { kind: 'add', componentId: 'geometry.axes', to: graph, portId: 'axes' } });
    const plane = add(axes);
    expect(start()).toMatchObject({ label: 'Connect axes', fix: { kind: 'connect', from: plane } });
    studio().connect({ source: plane, sourceHandle: 'object', target: graph, targetHandle: 'axes' });
    expect(start()).toMatchObject({ label: 'Show function_graph', fix: { kind: 'show', nodeId: graph, componentId: 'animation.create' } });
    add(create, [graph]);
    expect(start()).toBeNull();
  });

  it('offers a block only for inputs that few blocks fit', () => {
    expect(providerFor(all, needed)).toBeNull();
    expect(providerFor(all, port('tracker', 'tracker', { required: true }))).toMatchObject({ component: { id: 'reactive.scalar_tracker' }, outputId: 'tracker' });
    expect(providerFor(all, port('steps', 'animation', { required: true }))).toBeNull();
  });

  it('moves the time cursor to the result of the last animation, unless that takes its object away', () => {
    const before: TimelineEvent[] = [{ id: 'a', nodeId: 'a', start: 0, duration: 2 }];
    const at = (start: number) => [...before, { id: 'b', nodeId: 'b', start, duration: 1 }];
    expect(cursorAfter({ id: 'animation.create' }, 'b', before, at(2))).toBe(3);
    expect(cursorAfter({ id: 'animation.create' }, 'b', before, at(0.5))).toBeNull();
    expect(cursorAfter({ id: 'animation.fade_out' }, 'b', before, at(2))).toBeNull();
    expect(cursorAfter({ id: 'geometry.circle' }, 'c', before, at(2))).toBeNull();
  });

  it('selects every block at once', () => {
    add(circle); add(axes);
    studio().selectAll();
    expect(studio().nodes.every((node) => node.selected)).toBe(true);
  });

  it('finds blocks by everyday words, and says where sound and pictures are', () => {
    const graph = { ...curve, presentation: { icon: '', summary: [], groups: [], parameters: {}, ports: { inputs: {}, outputs: {} }, searchWords: ['sine wave'] } };
    expect(matchesWords(graph, ['sine', 'wave'])).toBe(true);
    expect(matchesWords(curve, ['sine'])).toBe(false);
    expect([searchAdvice('music'), searchAdvice('a photo'), searchAdvice('circle')]).toEqual(['sound', 'picture', null]);
  });
});
