import { formatElapsed } from './renderStatus';
import type { BackendChoice, ComponentDefinition, RenderBackend, RendererCapabilities, RenderJob, ValidationIssue } from './types';

export type RenderNeeds = { threeD: boolean; tex: boolean; cairoOnly: boolean };

/** What the blocks of the scene need from the renderer. */
export function renderNeeds(nodes: ReadonlyArray<{ componentId: string }>, components: readonly ComponentDefinition[]): RenderNeeds {
  const byId = new Map(components.map((component) => [component.id, component.capabilities]));
  const used = nodes.map((node) => byId.get(node.componentId));
  return {
    threeD: used.some((item) => item?.dimension === '3d'),
    tex: used.some((item) => item?.requiresTex),
    cairoOnly: used.some((item) => item?.opengl === false),
  };
}

/** The renderer that `auto` stands for. The API decides in the same way. */
export function resolveBackend(choice: BackendChoice, needs: RenderNeeds, capabilities: RendererCapabilities | null | undefined): RenderBackend {
  if (choice !== 'auto') return choice;
  return capabilities?.opengl && needs.threeD && !needs.cairoOnly ? 'opengl' : 'cairo';
}

export function backendName(choice: BackendChoice): string {
  return choice === 'auto' ? 'Auto (GPU for 3D)' : choice === 'opengl' ? 'OpenGL GPU' : 'Cairo';
}

export type Recovery = 'builtin-formulas' | 'use-cairo' | 'use-opengl' | 'preview-quality' | 'smaller-part' | 'retry';

export const RECOVERY_LABELS: Record<Recovery, string> = {
  'builtin-formulas': 'Use built-in formulas',
  'use-cairo': 'Use Cairo',
  'use-opengl': 'Use the graphics card',
  'preview-quality': 'Render at preview quality',
  'smaller-part': 'Render only a part',
  retry: 'Try again',
};

/** The one-click ways out of a failed render that can work for these problems. */
export function recoveries(issues: readonly ValidationIssue[], context: {
  backend: RenderBackend; threeD: boolean; opengl: boolean; production: boolean; part?: boolean;
}): Recovery[] {
  const codes = new Set(issues.map((issue) => issue.code));
  const found: Recovery[] = [];
  if (codes.has('render.tex_missing')) found.push('builtin-formulas');
  if (codes.has('render.opengl') || codes.has('render.opengl_unavailable') || codes.has('render.opengl_unsupported')) found.push('use-cairo');
  const tooHeavy = codes.has('render.stalled') || codes.has('render.time_limit') || codes.has('render.memory');
  if (tooHeavy && context.production) found.push('preview-quality');
  if (tooHeavy && context.threeD && context.opengl && context.backend === 'cairo') found.push('use-opengl');
  if (tooHeavy && !context.part) found.push('smaller-part');
  if (codes.has('render.process') || codes.has('render.stalled')) found.push('retry');
  return found;
}

/** Drawing 3D on the processor at full size takes minutes; a tested graphics card needs seconds. */
export function slowChoice(needs: RenderNeeds, backend: RenderBackend, quality: string | undefined, capabilities: RendererCapabilities | null | undefined): boolean {
  return needs.threeD && !needs.cairoOnly && backend === 'cairo' && quality === 'production' && Boolean(capabilities?.opengl);
}

/** Encoding and checking come after the last animation. */
export const drawing = (job: RenderJob) => job.status === 'running' && (job.stage ?? 'running') === 'running';

/** "Animation 14 / 31", or nothing until the first one starts. */
export function animationCount(job: RenderJob): string | null {
  const progress = job.progress;
  if (!progress || !drawing(job)) return null;
  const total = progress.totalAnimations;
  const at = progress.completedAnimations + 1;
  if (total === null) return `Animation ${at}`;
  return total > 0 ? `Animation ${Math.min(at, total)} / ${total}` : null;
}

export function timeLeft(job: RenderJob): string | null {
  const seconds = job.progress?.etaSeconds;
  return seconds == null || !drawing(job) ? null : seconds < 1 ? 'almost done' : `about ${formatElapsed(Math.ceil(seconds))} left`;
}

/** What a finished render did not have to draw again. */
export function reuseText(job: RenderJob): string | null {
  if (job.reused === 'composition') return 'Nothing had changed, so the verified MP4 was used again.';
  if (job.reused === 'visual') return 'The picture was used again. Only sound and captions are new.';
  const again = job.progress?.cacheReusedAnimations ?? 0;
  const total = job.progress?.totalAnimations;
  return again > 0 ? `${again}${total ? ` of ${total}` : ''} animation${(total ?? again) === 1 ? '' : 's'} did not need drawing again.` : null;
}
