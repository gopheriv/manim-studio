import { useCallback, useEffect, useState } from 'react';
import { useStudio } from '../store';
import type { ProjectDocument, RenderJob, StudioNode } from '../types';

export type ParabolaLessonStep = 'select-shift' | 'change-shift' | 'preview' | 'export' | 'complete';

export type ParabolaLesson = {
  projectId: string;
  shiftNodeId: string;
  baselineShiftY: number;
  step: ParabolaLessonStep;
};

/** The example that opens with the guided lesson. */
export const isLessonExample = (example: { name: string }) => example.name.toLowerCase().includes('parabola');

export function createParabolaLessonForExample(exampleName: string, opened: ProjectDocument): ParabolaLesson | null {
  if (!isLessonExample({ name: exampleName })) return null;
  const shiftNode = opened.graph.nodes.find((node) => node.componentId === 'animation.shift');
  if (!shiftNode) return null;
  return {
    projectId: opened.id,
    shiftNodeId: shiftNode.id,
    baselineShiftY: Number(shiftNode.parameters.y ?? 0),
    step: 'select-shift',
  };
}

export function nextParabolaLessonStep(
  lesson: ParabolaLesson,
  context: {
    currentProjectId: string | undefined;
    nodes: readonly StudioNode[];
    selectedNodeId: string | null;
    previewFrameCurrent: boolean;
    previewFrameTime: number | undefined;
    job: RenderJob | null;
  },
): ParabolaLesson {
  if (context.currentProjectId !== lesson.projectId) return lesson;
  const shift = context.nodes.find((node) => node.id === lesson.shiftNodeId);
  if (!shift) return lesson;
  if (lesson.step === 'select-shift' && context.selectedNodeId === shift.id) {
    return { ...lesson, step: 'change-shift' };
  }
  if (lesson.step === 'change-shift' && Number(shift.data.parameters.y) !== lesson.baselineShiftY) {
    return { ...lesson, step: 'preview' };
  }
  if (lesson.step === 'preview' && context.previewFrameCurrent && Math.abs((context.previewFrameTime ?? -1) - 5) < 0.02) {
    return { ...lesson, step: 'export' };
  }
  if (lesson.step === 'export' && context.job?.status === 'succeeded' && context.job.artifactUrl) {
    return { ...lesson, step: 'complete' };
  }
  return lesson;
}

export function useParabolaLesson({ currentProjectId }: { currentProjectId: string | undefined }) {
  const [parabolaLesson, setParabolaLesson] = useState<ParabolaLesson | null>(null);
  const activeParabolaLesson = parabolaLesson?.projectId === currentProjectId ? parabolaLesson : null;

  // Persist store-driven transitions (selecting Shift block, editing Shift y) as soon as Zustand updates.
  useEffect(() => {
    if (!activeParabolaLesson) return;
    return useStudio.subscribe((state) => {
      setParabolaLesson((current) => {
        if (!current) return current;
        const next = nextParabolaLessonStep(current, {
          currentProjectId: state.project?.id,
          nodes: state.nodes,
          selectedNodeId: state.selectedNodeId,
          previewFrameCurrent: false,
          previewFrameTime: undefined,
          job: null,
        });
        return next === current ? current : next;
      });
    });
  }, [activeParabolaLesson]);

  // Persist preview-driven transition ('preview' -> 'export') when a still frame at 5.00s completes.
  const notifyPreviewFrame = useCallback((previewFrameTime: number) => {
    const state = useStudio.getState();
    setParabolaLesson((current) => {
      if (!current) return current;
      const next = nextParabolaLessonStep(current, {
        currentProjectId: state.project?.id,
        nodes: state.nodes,
        selectedNodeId: state.selectedNodeId,
        previewFrameCurrent: true,
        previewFrameTime,
        job: null,
      });
      return next === current ? current : next;
    });
  }, []);

  // Persist render-driven transition ('export' -> 'complete') when a render finishes with an MP4 artifact.
  const notifyRenderJob = useCallback((job: RenderJob) => {
    const state = useStudio.getState();
    setParabolaLesson((current) => {
      if (!current) return current;
      const next = nextParabolaLessonStep(current, {
        currentProjectId: state.project?.id,
        nodes: state.nodes,
        selectedNodeId: state.selectedNodeId,
        previewFrameCurrent: false,
        previewFrameTime: undefined,
        job,
      });
      return next === current ? current : next;
    });
  }, []);

  return {
    activeParabolaLesson,
    setParabolaLesson,
    notifyPreviewFrame,
    notifyRenderJob,
  };
}
