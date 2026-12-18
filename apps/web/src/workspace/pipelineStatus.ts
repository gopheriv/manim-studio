import type { PipelineStage } from '../types';

export const PIPELINE_STAGES: ReadonlyArray<{ id: PipelineStage; label: string }> = [
  { id: 'storyboarding', label: 'Storyboard' },
  { id: 'lowering', label: 'Build blocks' },
  { id: 'validating', label: 'Compile & verify' },
  { id: 'simulating', label: 'Visual twin' },
  { id: 'rendering_preview', label: 'Preview render' },
  { id: 'inspecting', label: 'Vision check' },
];

const ACTIVE_PIPELINE_STATUSES = new Set([
  'created',
  'retrieving',
  'proposing',
  'validating',
  'repairing',
  ...PIPELINE_STAGES.map((stage) => stage.id),
]);

export function isPipelineActive(status: string): boolean {
  return ACTIVE_PIPELINE_STATUSES.has(status);
}
