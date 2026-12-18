import { describe, expect, it } from 'vitest';
import type { ProjectDocument, RenderJob, StudioNode } from '../types';
import { createParabolaLessonForExample, nextParabolaLessonStep } from './useParabolaLesson';

const parabolaProject: ProjectDocument = {
  schemaVersion: '1.0.0',
  id: 'proj-parabola',
  name: 'Parabola (editable copy)',
  graph: {
    schemaVersion: '1.0.0',
    nodes: [
      { id: 'shift-1', componentId: 'animation.shift', parameters: { x: 0, y: 1 }, position: { x: 0, y: 0 } },
    ],
    edges: [],
  },
  timeline: [],
  scene: { background: '#101722', quality: 'preview', frameRate: 30, frameWidth: 14.222, frameHeight: 8 },
  createdAt: '2026-01-01T00:00:00Z',
  updatedAt: '2026-01-01T00:00:00Z',
};

function shiftNode(y: number): StudioNode {
  return {
    id: 'shift-1',
    type: 'studio',
    position: { x: 0, y: 0 },
    data: {
      componentId: 'animation.shift',
      name: 'Shift',
      category: 'Animation',
      description: 'Shifts a mobject',
      kind: 'shift',
      parameters: { x: 0, y },
      inputs: [],
      outputs: [],
    },
  };
}

describe('parabola lesson state progression', () => {
  it('initializes only for parabola examples containing an animation.shift node', () => {
    expect(createParabolaLessonForExample('Circle demo', parabolaProject)).toBeNull();
    const created = createParabolaLessonForExample('Shifting a Parabola', parabolaProject);
    expect(created).toEqual({
      projectId: 'proj-parabola',
      shiftNodeId: 'shift-1',
      baselineShiftY: 1,
      step: 'select-shift',
    });
  });

  it('progresses monotonically through select-shift -> change-shift -> preview -> export -> complete', () => {
    let lesson = createParabolaLessonForExample('Parabola', parabolaProject)!;

    // Does not advance for a different project
    expect(nextParabolaLessonStep(lesson, {
      currentProjectId: 'other-project',
      nodes: [shiftNode(1)],
      selectedNodeId: 'shift-1',
      previewFrameCurrent: false,
      previewFrameTime: undefined,
      job: null,
    }).step).toBe('select-shift');

    // Step 1a -> 1b: select shift node
    lesson = nextParabolaLessonStep(lesson, {
      currentProjectId: 'proj-parabola',
      nodes: [shiftNode(1)],
      selectedNodeId: 'shift-1',
      previewFrameCurrent: false,
      previewFrameTime: undefined,
      job: null,
    });
    expect(lesson.step).toBe('change-shift');

    // Step 1b -> 2: change y away from baseline
    lesson = nextParabolaLessonStep(lesson, {
      currentProjectId: 'proj-parabola',
      nodes: [shiftNode(2.5)],
      selectedNodeId: 'shift-1',
      previewFrameCurrent: false,
      previewFrameTime: undefined,
      job: null,
    });
    expect(lesson.step).toBe('preview');

    // Step 2 -> 3: preview still at 5.00s
    lesson = nextParabolaLessonStep(lesson, {
      currentProjectId: 'proj-parabola',
      nodes: [shiftNode(2.5)],
      selectedNodeId: null,
      previewFrameCurrent: true,
      previewFrameTime: 5.0,
      job: null,
    });
    expect(lesson.step).toBe('export');

    // Step 3 persists when playhead moves or previewFrame is cleared (no regression back to 'preview')
    lesson = nextParabolaLessonStep(lesson, {
      currentProjectId: 'proj-parabola',
      nodes: [shiftNode(2.5)],
      selectedNodeId: null,
      previewFrameCurrent: false,
      previewFrameTime: undefined,
      job: null,
    });
    expect(lesson.step).toBe('export');

    // Step 3 -> complete: render succeeded with MP4 artifact even after previewFrame was cleared
    const succeededJob: RenderJob = {
      id: 'job-1',
      status: 'succeeded',
      createdAt: '2026-01-01T00:00:00Z',
      updatedAt: '2026-01-01T00:00:10Z',
      artifactUrl: '/api/renders/job-1/artifacts',
    };
    lesson = nextParabolaLessonStep(lesson, {
      currentProjectId: 'proj-parabola',
      nodes: [shiftNode(2.5)],
      selectedNodeId: null,
      previewFrameCurrent: false,
      previewFrameTime: undefined,
      job: succeededJob,
    });
    expect(lesson.step).toBe('complete');
  });
});
