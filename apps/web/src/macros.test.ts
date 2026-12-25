import { beforeEach, describe, expect, it } from 'vitest';
import { edgeView, foldedHeight, graphView, MACRO_WIDTH } from './graphView';
import { blockNames, chosenMacro, innerHandle, macroChoice, macroGraph, macroHandle } from './macros';
import { componentMapFor, toProjectDocument, useStudio } from './store';
import type { ComponentDefinition, ProjectDocument } from './types';
import { isValidProjectDocument } from './workspace/projectValidation';

const block = (id: string, behavior: 'object' | 'animation', parameters: ComponentDefinition['parameters'], inputs: string[], output: string): ComponentDefinition => ({
  id, version: '1.0.0', name: id, category: behavior === 'animation' ? 'Animation' : 'Shapes', description: '', engine: 'manim', kind: id, executionBehavior: behavior, parameters,
  inputs: inputs.map((port) => ({ id: port, label: port, type: port === 'object' ? 'mobject' : port, required: true })), outputs: [{ id: output === 'mobject' ? 'object' : output, label: output, type: output }],
} as unknown as ComponentDefinition);
const text = block('text', 'object', { text: { type: 'text', default: 'Text' }, x: { type: 'number', default: 0 } }, [], 'mobject');
const frame = block('frame', 'object', { buff: { type: 'number', default: 0.2 } }, ['object'], 'mobject');
const write = block('write', 'animation', {}, ['object'], 'animation');
const studio = () => useStudio.getState();
const link = (nodeId: string) => ({ links: [{ nodeId, handleId: 'object', handleType: 'source' as const, portId: 'object' }] });
const chapter = () => studio().chapters[0];

/** text -> frame -> write, and the text is written too. The frame and its animation become the block. */
function framed() {
  const label = studio().insertBlock(text, { x: 0, y: 0 }, { parameters: { text: 'Slope' } });
  const box = studio().insertBlock(frame, { x: 200, y: 0 }, { ...link(label), parameters: { buff: 0.5 } });
  const show = studio().insertBlock(write, { x: 400, y: 0 }, link(box));
  const ids = [box, show];
  const choice = macroChoice(new Set(ids), studio().nodes, studio().edges, componentMapFor(studio().components));
  const id = studio().makeMacro(ids, 'Framed', chosenMacro(choice))!;
  return { label, box, show, id, choice };
}

describe('reusable blocks', () => {
  beforeEach(() => {
    useStudio.setState({ nodes: [], edges: [], timeline: [], chapters: [], folded: new Set(), selectedMacroId: null, historyPast: [], historyFuture: [], clipboard: null, project: null, components: [text, frame, write] });
  });

  it('shows changed parameters and the wires that cross its edge at first', () => {
    const { box, choice } = framed();
    expect(choice.parameters).toMatchObject([{ nodeId: box, name: 'buff', default: 0.5, on: true }]);
    expect(choice.inputs.filter((item) => item.on)).toMatchObject([{ nodeId: box, handle: 'object' }]);
    expect(choice.outputs).toMatchObject([{ nodeId: box, handle: 'object', on: false }]);
  });

  it('is closed and selected once made, and one undo takes it back', () => {
    const { id } = framed();
    expect(studio()).toMatchObject({ selectedMacroId: id, selectedNodeId: null });
    expect(studio().folded.has(id)).toBe(true);
    studio().undo();
    expect(studio().chapters).toEqual([]);
    expect(studio().nodes).toHaveLength(3);
  });

  it('is drawn as one block whose ports take the wires of the blocks inside', () => {
    const { label, box, id } = framed();
    const view = graphView(studio().nodes, studio().chapters, studio().timeline, studio().folded, new Set());
    expect(view.nodes.find((node) => node.type === 'chapter')).toMatchObject({ width: MACRO_WIDTH, height: foldedHeight(chapter()), draggable: true });
    const handle = macroHandle('in', { nodeId: box, handle: 'object' });
    expect(edgeView(studio().edges, studio().chapters, studio().folded)).toMatchObject([{ source: label, target: `chapter:${id}`, targetHandle: handle }]);
    expect(innerHandle(handle)).toEqual({ nodeId: box, handle: 'object' });
    expect(innerHandle('in')).toBeNull();
  });

  it('comes back from the library with new IDs that name the copy and with its own values', () => {
    framed();
    const document = toProjectDocument(studio());
    const saved = macroGraph(chapter(), document.graph, document.timeline);
    expect(saved.graph.edges).toHaveLength(1);
    const before = studio().chapters.length;
    studio().insertGraphTemplate(saved.graph, saved.timeline, { name: 'Framed', definition: { ...saved.macro, sourceId: 'lib' } });
    const copy = studio().chapters[before];
    expect(copy.nodeIds.every((nodeId) => nodeId.startsWith(`${copy.id}-`))).toBe(true);
    expect(copy.macro?.parameters[0]).toMatchObject({ nodeId: copy.nodeIds[0], name: 'buff', default: 0.5 });
    expect(copy.macro?.sourceId).toBe('lib');
    // A copy of the copy has IDs of the same length.
    const again = macroGraph(copy, toProjectDocument(studio()).graph, studio().timeline);
    expect(again.graph.nodes.map((node) => node.id)).toEqual(saved.graph.nodes.map((node) => node.id));
    // The first one is not changed by setting the second.
    studio().updateParameter(copy.nodeIds[0], 'buff', 1);
    expect(studio().nodes.find((node) => node.id === chapter().nodeIds[0])?.data.parameters.buff).toBe(0.5);
  });

  it('is duplicated as a block', () => {
    framed();
    studio().duplicateNodes(chapter().nodeIds);
    const [first, second] = studio().chapters;
    expect(second.macro?.parameters[0].nodeId).toBe(second.nodeIds[0]);
    expect(second.id).not.toBe(first.id);
    expect(studio().folded.has(second.id)).toBe(true);
  });

  it('no longer shows what belonged to a deleted block', () => {
    const { box } = framed();
    studio().removeNodes([box]);
    expect(chapter().macro).toMatchObject({ parameters: [], inputs: [] });
  });

  it('is saved with the project and can be turned back into a chapter', () => {
    const { box, id } = framed();
    const document = toProjectDocument(studio());
    expect(isValidProjectDocument(document)).toBe(true);
    expect(isValidProjectDocument({ ...document, chapters: [{ ...document.chapters![0], macro: { parameters: [{ nodeId: 3 }], inputs: [], outputs: [] } }] })).toBe(false);
    useStudio.setState({ folded: new Set() });
    studio().loadProject(structuredClone(document) as ProjectDocument);
    expect(studio().folded.has(id)).toBe(true);
    expect(blockNames(studio().nodes, studio().chapters).get(box)).toBe('Framed › frame');
    studio().openMacro(id);
    expect(chapter()).toEqual({ id, name: 'Framed', color: chapter().color, nodeIds: chapter().nodeIds });
    expect(blockNames(studio().nodes, studio().chapters).get(box)).toBe('frame');
  });
});
