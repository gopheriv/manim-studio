import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { componentMapFor, getComponentById, toProjectDocument, useStudio } from './store';
import { captureProposalIdentity, captureSceneIdentity } from './workspace/projectDocuments';
import type { ComponentDefinition } from './types';

function component(id: string, name: string, category: string, kind: string,
                   parameters: ComponentDefinition['parameters'], inputs: ComponentDefinition['inputs'],
                   outputs: ComponentDefinition['outputs']): ComponentDefinition {
  return { id, version: '1.0.0', name, category, description: `${name} component`, engine: 'manim_ce', kind,
    parameters, inputs, outputs, tags: [] };
}

const circle = component('geometry.circle', 'Circle', 'Geometry', 'circle',
  { radius: { type: 'number', default: 1, min: 0.05, max: 8 } }, [],
  [{ id: 'object', label: 'Object', type: 'mobject', required: false, multiple: false }]);
const create = component('animation.create', 'Create', 'Animation', 'create', {},
  [{ id: 'object', label: 'Object', type: 'mobject', required: true, multiple: false }],
  [{ id: 'animation', label: 'Animation', type: 'animation', required: false, multiple: false }]);
const delay = component('control.delay', 'Delay', 'Control', 'wait', {}, [],
  [{ id: 'animation', label: 'Animation', type: 'animation', required: false, multiple: false }]);
const sequence = component('control.sequence', 'Sequence', 'Control', 'control_sequence', {},
  [{ id: 'steps', label: 'Steps', type: 'animation', required: true, multiple: true }], []);
const cameraMove = { ...component('camera.move', 'Move Camera', 'Camera', 'camera_move', {}, [],
  [{ id: 'animation', label: 'Animation', type: 'animation', required: false, multiple: false }]),
executionBehavior: 'animation' as const };

describe('studio graph state', () => {
  beforeEach(() => {
    useStudio.setState({ nodes: [], edges: [], timeline: [], project: null, dirty: false,
      selectedNodeId: null, components: [circle, create], historyPast: [], historyFuture: [],
      clipboard: null, pasteCount: 0 });
  });

  afterEach(() => { vi.useRealTimers(); });

  it('saves a layout-only drag as dirty without invalidating render content or an untouched parameter reference', () => {
    useStudio.getState().addNode(circle, { x: 0, y: 0 });
    useStudio.setState({ dirty: false });
    const original = useStudio.getState();
    const before = captureSceneIdentity(original, 'new:draft', 's');
    const patchBase = captureProposalIdentity(original, 'new:draft', 's');
    original.setNodes(original.nodes.map((node) => ({ ...node, position: { x: 64, y: 48 } })));
    const moved = useStudio.getState();
    expect(moved.dirty).toBe(true);
    expect(toProjectDocument(moved).graph.nodes[0].position).toEqual({ x: 64, y: 48 });
    expect(moved.nodes[0].data.parameters).toBe(original.nodes[0].data.parameters);
    expect(captureSceneIdentity(moved, 'new:draft', 's')).toEqual(before);
    expect(captureProposalIdentity(moved, 'new:draft', 's')).not.toEqual(patchBase);
  });

  it('merges consecutive edits of one parameter into a single undo step', () => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date('2026-01-01T00:00:00Z'));
    const store = useStudio.getState();
    const nodeId = store.addNode(circle, { x: 0, y: 0 });
    const steps = () => useStudio.getState().historyPast.length;
    const before = steps();
    // Typing "2.75" stores 2, 2.7 and 2.75 in quick succession.
    for (const value of [2, 2.7, 2.75]) { store.updateParameter(nodeId, 'radius', value); vi.advanceTimersByTime(150); }
    expect(steps()).toBe(before + 1);
    useStudio.getState().undo();
    expect(useStudio.getState().nodes[0].data.parameters.radius).toBe(1);
    useStudio.getState().redo();
    expect(useStudio.getState().nodes[0].data.parameters.radius).toBe(2.75);

    // A pause, another parameter or node, or an undo starts a new step.
    const afterRedo = steps();
    store.updateParameter(nodeId, 'radius', 3);
    vi.advanceTimersByTime(2000);
    store.updateParameter(nodeId, 'radius', 4);
    expect(steps()).toBe(afterRedo + 2);
    const other = store.addNode(circle, { x: 200, y: 0 });
    const withOther = steps();
    store.updateParameter(other, 'radius', 2);
    store.updateParameter(nodeId, 'radius', 5);
    store.updateParameter(other, 'radius', 3);
    expect(steps()).toBe(withOther + 3);
  });

  it('adds a connected animation with its timeline event as one undo step', () => {
    const store = useStudio.getState();
    const circleId = store.addNode(circle, { x: 0, y: 0 });
    const steps = useStudio.getState().historyPast.length;
    const createId = store.addConnectedNode(create, { x: 270, y: 0 }, { nodeId: circleId, handleId: 'object', handleType: 'source', portId: 'object', select: false });
    let state = useStudio.getState();
    expect(state.historyPast).toHaveLength(steps + 1);
    expect(state.edges).toEqual([expect.objectContaining({ source: circleId, sourceHandle: 'object', target: createId, targetHandle: 'object' })]);
    expect(state.timeline.map((event) => event.nodeId)).toEqual([createId]);
    expect(state.selectedNodeId).toBe(circleId);
    state.undo();
    state = useStudio.getState();
    expect(state.nodes.map((node) => node.id)).toEqual([circleId]);
    expect(state.edges).toEqual([]);
    expect(state.timeline).toEqual([]);

    state.redo();
    expect(useStudio.getState().nodes.map((node) => node.id)).toEqual([circleId, createId]);

    // Dragging back from an input adds the provider on the other side and selects it.
    const second = store.addConnectedNode(circle, { x: -270, y: 0 }, { nodeId: createId, handleId: 'object', handleType: 'target', portId: 'object' });
    state = useStudio.getState();
    expect(state.edges.at(-1)).toEqual(expect.objectContaining({ source: second, target: createId, targetHandle: 'object' }));
    expect(state.selectedNodeId).toBe(second);
  });

  it('creates nodes with registry defaults and updates parameters', () => {
    const nodeId = useStudio.getState().addNode(circle, { x: 120, y: 80 });
    useStudio.getState().updateParameter(nodeId, 'radius', 2.5);
    const node = useStudio.getState().nodes[0];
    expect(node.position).toEqual({ x: 120, y: 80 });
    expect(node.data.parameters.radius).toBe(2.5);
    expect(useStudio.getState().dirty).toBe(true);
  });

  it('removes connected edges and animation timeline entries with a node', () => {
    const circleId = useStudio.getState().addNode(circle, { x: 0, y: 0 });
    const createId = useStudio.getState().addNode(create, { x: 300, y: 0 });
    useStudio.getState().connect({ source: circleId, target: createId, sourceHandle: 'object', targetHandle: 'object' });
    expect(useStudio.getState().timeline).toHaveLength(1);
    useStudio.getState().removeNodes([createId]);
    expect(useStudio.getState().nodes.map((node) => node.id)).toEqual([circleId]);
    expect(useStudio.getState().edges).toHaveLength(0);
    expect(useStudio.getState().timeline).toHaveLength(0);
  });

  it('restores a deleted node and its connections with one undo', () => {
    const circleId = useStudio.getState().addNode(circle, { x: 0, y: 0 });
    const createId = useStudio.getState().addNode(create, { x: 300, y: 0 });
    useStudio.getState().connect({ source: circleId, target: createId, sourceHandle: 'object', targetHandle: 'object' });
    const edgeId = useStudio.getState().edges[0].id;
    useStudio.getState().removeNodes([createId], [edgeId]);
    expect(useStudio.getState().edges).toHaveLength(0);
    useStudio.getState().undo();
    expect(useStudio.getState().nodes.map((node) => node.id)).toEqual([circleId, createId]);
    expect(useStudio.getState().edges.map((edge) => edge.id)).toEqual([edgeId]);
    expect(useStudio.getState().timeline).toHaveLength(1);
  });

  it('removes a selected connection on its own', () => {
    const circleId = useStudio.getState().addNode(circle, { x: 0, y: 0 });
    const createId = useStudio.getState().addNode(create, { x: 300, y: 0 });
    useStudio.getState().connect({ source: circleId, target: createId, sourceHandle: 'object', targetHandle: 'object' });
    useStudio.getState().removeNodes([], [useStudio.getState().edges[0].id]);
    expect(useStudio.getState().nodes).toHaveLength(2);
    expect(useStudio.getState().edges).toHaveLength(0);
  });

  it('adds Delay to the timeline but keeps Sequence as a graph constraint', () => {
    const delayId = useStudio.getState().addNode(delay, { x: 0, y: 0 });
    const sequenceId = useStudio.getState().addNode(sequence, { x: 320, y: 0 });
    expect(useStudio.getState().timeline.map((event) => event.nodeId)).toEqual([delayId]);
    expect(useStudio.getState().nodes.map((node) => node.id)).toContain(sequenceId);
  });

  it('schedules animation behavior independently of the display category', () => {
    useStudio.getState().addNode(cameraMove, { x: 0, y: 0 });
    expect(useStudio.getState().timeline).toHaveLength(1);
    expect(useStudio.getState().nodes[0].data.category).toBe('Camera');
    expect(useStudio.getState().nodes[0].data.executionBehavior).toBe('animation');
  });

  it('round-trips editable graph data through the project document', () => {
    const nodeId = useStudio.getState().addNode(circle, { x: 140, y: 90 });
    useStudio.getState().updateParameter(nodeId, 'radius', 1.75);
    const document = toProjectDocument(useStudio.getState(), 'Round trip');
    useStudio.getState().loadProject(document);
    expect(useStudio.getState().nodes[0].data.parameters.radius).toBe(1.75);
    expect(useStudio.getState().nodes[0].position).toEqual({ x: 140, y: 90 });
    expect(useStudio.getState().dirty).toBe(false);
  });

  it('switches scenes while preserving the edited graph in the project document', () => {
    const nodeId = useStudio.getState().addNode(circle, { x: 140, y: 90 });
    const first = toProjectDocument(useStudio.getState(), 'Two scenes');
    const secondScene = {
      id: crypto.randomUUID(),
      name: 'Second scene',
      graph: {
        schemaVersion: '1.0.0' as const,
        nodes: [{ id: 'second-circle', componentId: circle.id, parameters: { radius: 3 }, position: { x: 400, y: 120 } }],
        edges: [],
      },
      timeline: [],
      rendererConfig: first.scene,
      createdAt: first.createdAt,
      updatedAt: first.updatedAt,
    };
    const withSecond = { ...first, scenes: [...(first.scenes ?? []), secondScene] };
    useStudio.getState().loadProject(withSecond);
    useStudio.getState().updateParameter(nodeId, 'radius', 2.5);
    useStudio.getState().selectScene(secondScene.id);

    expect(useStudio.getState().nodes[0].id).toBe('second-circle');
    expect(useStudio.getState().nodes[0].data.parameters.radius).toBe(3);
    expect(useStudio.getState().project?.scenes?.find((scene) => scene.id === first.activeSceneId)?.graph.nodes[0].parameters.radius).toBe(2.5);
    const saved = toProjectDocument(useStudio.getState(), 'Two scenes');
    expect(saved.scenes).toHaveLength(2);
    expect(saved.activeSceneId).toBe(secondScene.id);
  });

  it('inserts validated generated graph content and selects a newly added node', () => {
    const circleId = useStudio.getState().addNode(circle, { x: 0, y: 0 });
    useStudio.getState().applyGeneratedGraph({
      schemaVersion: '1.0.0',
      nodes: [
        { id: circleId, componentId: circle.id, parameters: { radius: 1 }, position: { x: 0, y: 0 } },
        { id: 'draw', componentId: create.id, parameters: {}, position: { x: 300, y: 0 } },
      ],
      edges: [{ id: 'edge', source: circleId, target: 'draw', sourceHandle: 'object', targetHandle: 'object' }],
    }, [{ id: 'event', nodeId: 'draw', start: 0, duration: 1 }]);
    expect(useStudio.getState().nodes).toHaveLength(2);
    expect(useStudio.getState().edges).toHaveLength(1);
    expect(useStudio.getState().selectedNodeId).toBe('draw');
    expect(useStudio.getState().dirty).toBe(true);
  });

  it('keeps the current selection when an applied repair adds no nodes', () => {
    const circleId = useStudio.getState().addNode(circle, { x: 0, y: 0 });
    useStudio.getState().setSelectedNodeId(circleId);
    useStudio.getState().applyGeneratedGraph({
      schemaVersion: '1.0.0',
      nodes: [{ id: circleId, componentId: circle.id, parameters: { radius: 2 }, position: { x: 0, y: 0 } }],
      edges: [],
    }, []);
    expect(useStudio.getState().selectedNodeId).toBe(circleId);
    expect(useStudio.getState().nodes[0].selected).toBe(true);
    expect(useStudio.getState().nodes[0].data.parameters.radius).toBe(2);
  });

  it('inserts a saved graph template without replacing existing nodes and offsets its timeline', () => {
    const existingCircle = useStudio.getState().addNode(circle, { x: 0, y: 0 });
    const existingCreate = useStudio.getState().addNode(create, { x: 300, y: 0 });
    useStudio.getState().connect({ source: existingCircle, target: existingCreate, sourceHandle: 'object', targetHandle: 'object' });

    const insertedId = useStudio.getState().insertGraphTemplate({
      schemaVersion: '1.0.0',
      nodes: [
        { id: 'template-circle', componentId: circle.id, parameters: { radius: 2 }, position: { x: 20, y: 30 } },
        { id: 'template-create', componentId: create.id, parameters: {}, position: { x: 240, y: 30 } },
      ],
      edges: [{ id: 'template-edge', source: 'template-circle', target: 'template-create', sourceHandle: 'object', targetHandle: 'object' }],
    }, [{ id: 'template-event', nodeId: 'template-create', start: 0.5, duration: 2 }]);

    const state = useStudio.getState();
    expect(state.nodes).toHaveLength(4);
    expect(state.edges).toHaveLength(2);
    expect(state.timeline).toHaveLength(2);
    expect(insertedId).toBeTruthy();
    expect(state.nodes.some((node) => node.id === insertedId)).toBe(true);
    expect(state.edges[1].source).not.toBe('template-circle');
    expect(state.edges[1].target).not.toBe('template-create');
    expect(state.timeline[1].start).toBeGreaterThanOrEqual(state.timeline[0].start + state.timeline[0].duration);
    expect(state.selectedNodeId).toBe(insertedId);
    expect(state.dirty).toBe(true);

    useStudio.getState().undo();
    expect(useStudio.getState().nodes).toHaveLength(2);
    expect(useStudio.getState().edges).toHaveLength(1);
    expect(useStudio.getState().timeline).toHaveLength(1);
  });

  it('undoes and redoes parameter edits and node movement', () => {
    const nodeId = useStudio.getState().addNode(circle, { x: 140, y: 90 });
    useStudio.getState().updateParameter(nodeId, 'radius', 2.5);
    useStudio.getState().undo();
    expect(useStudio.getState().nodes[0].data.parameters.radius).toBe(1);
    useStudio.getState().redo();
    expect(useStudio.getState().nodes[0].data.parameters.radius).toBe(2.5);

    useStudio.getState().beginHistory();
    useStudio.getState().setNodes(useStudio.getState().nodes.map((node) => ({ ...node, position: { x: 220, y: 170 } })));
    useStudio.getState().undo();
    expect(useStudio.getState().nodes[0].position).toEqual({ x: 140, y: 90 });
  });

  it('duplicates a connected selection and its timeline, then undoes it as one action', () => {
    const circleId = useStudio.getState().addNode(circle, { x: 0, y: 0 });
    const createId = useStudio.getState().addNode(create, { x: 300, y: 0 });
    useStudio.getState().connect({ source: circleId, target: createId, sourceHandle: 'object', targetHandle: 'object' });
    useStudio.getState().duplicateNodes([circleId, createId]);
    const duplicated = useStudio.getState();
    expect(duplicated.nodes).toHaveLength(4);
    expect(duplicated.edges).toHaveLength(2);
    expect(duplicated.timeline).toHaveLength(2);
    expect(new Set(duplicated.nodes.map((node) => node.id)).size).toBe(4);
    expect(duplicated.timeline[1].start).toBeGreaterThanOrEqual(duplicated.timeline[0].start + duplicated.timeline[0].duration);

    useStudio.getState().undo();
    expect(useStudio.getState().nodes).toHaveLength(2);
    expect(useStudio.getState().edges).toHaveLength(1);
    expect(useStudio.getState().timeline).toHaveLength(1);
    useStudio.getState().redo();
    expect(useStudio.getState().nodes).toHaveLength(4);
  });

  it('copies and pastes a node with a new ID into the next clear spot', () => {
    const nodeId = useStudio.getState().addNode(circle, { x: 10, y: 20 });
    useStudio.getState().copyNodes([nodeId]);
    useStudio.getState().pasteNodes();
    expect(useStudio.getState().nodes).toHaveLength(2);
    expect(useStudio.getState().nodes[1].id).not.toBe(nodeId);
    expect(useStudio.getState().nodes[1].position).toEqual({ x: 10, y: 90 });
    useStudio.getState().pasteNodes();
    expect(useStudio.getState().nodes[2].position).toEqual({ x: 10, y: 160 });
  });

  it('caches component catalog lookups per array reference and resets parameter merge state on loadProject', () => {
    const list = [circle, create];
    const map1 = componentMapFor(list);
    const map2 = componentMapFor(list);
    expect(map1).toBe(map2);
    expect(getComponentById(list, 'geometry.circle')).toBe(circle);
    expect(getComponentById(list, 'missing.block')).toBeUndefined();

    const nodeId = useStudio.getState().addNode(circle, { x: 0, y: 0 });
    useStudio.getState().updateParameter(nodeId, 'radius', 2);
    expect(useStudio.getState().lastParameterEdit?.key).toBe(`${nodeId}::radius`);

    const doc = toProjectDocument(useStudio.getState(), 'Saved');
    useStudio.getState().loadProject(doc);
    expect(useStudio.getState().lastParameterEdit).toBeNull();
  });

  it('commits multi-parameter gizmo edits as a single undo step', () => {
    const nodeId = useStudio.getState().addNode(circle, { x: 0, y: 0 });
    const historyBefore = useStudio.getState().historyPast.length;
    useStudio.getState().updateParameters(nodeId, { radius: 2.5, color: '#ff9900' });
    expect(useStudio.getState().historyPast.length).toBe(historyBefore + 1);
    expect(useStudio.getState().nodes[0].data.parameters).toEqual({ radius: 2.5, color: '#ff9900' });

    useStudio.getState().undo();
    expect(useStudio.getState().nodes[0].data.parameters).toEqual({ radius: 1 });
  });
});
