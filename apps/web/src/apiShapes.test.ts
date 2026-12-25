import { readFileSync } from 'node:fs';
import { describe, expect, it } from 'vitest';
import type { AudioClip, RendererCapabilities, RenderJob } from './types';

/** Every field the types know. The compiler rejects a list that misses one or names one that does not exist. */
const CAPABILITIES: Record<keyof RendererCapabilities, true> = {
  cairo: true, opengl: true, openglDetail: true, glRenderer: true, glVersion: true, nvenc: true, gpuName: true,
  verifiedBackends: true, tex: true, ffmpeg: true, formulas: true, colabCli: true,
};
const JOB: Record<keyof RenderJob, true> = {
  id: true, status: true, stage: true, attempt: true, createdAt: true, updatedAt: true, projectId: true, sceneId: true,
  revision: true, sceneName: true, message: true, artifactUrl: true, logsUrl: true, diagnostics: true, manifestUrl: true,
  visualStatus: true, visualFindingCount: true, budgetSeconds: true, budgetDeadline: true, hasAudio: true,
  subtitlesUrl: true, progress: true, reused: true, rendererBackend: true, formulas: true, renderRange: true,
  limitSeconds: true, rendererName: true,
};
const PROGRESS: Record<keyof NonNullable<RenderJob['progress']>, true> = {
  percent: true, completedAnimations: true, totalAnimations: true, currentLabel: true, currentNodeId: true,
  etaSeconds: true, framesPerSecond: true, cacheReusedAnimations: true,
};
const CLIP: Record<keyof AudioClip, true> = {
  id: true, label: true, kind: true, assetId: true, start: true, trimStart: true, duration: true, volume: true,
  fadeIn: true, fadeOut: true, muted: true, captionText: true,
};

// services/api/tests/test_api_shapes.py checks the same file against the API.
const shapes = JSON.parse(readFileSync(new URL('../../../services/api/tests/api_shapes.json', import.meta.url), 'utf8')) as Record<string, object>;
const names = (value: object) => Object.keys(value).sort();

describe('types of what the API sends', () => {
  it.each([
    ['renderer capabilities', shapes.rendererCapabilities, CAPABILITIES],
    ['render job', shapes.renderJob, JOB],
    ['render progress', (shapes.renderJob as { progress: object }).progress, PROGRESS],
    ['audio clip', shapes.audioClip, CLIP],
  ])('%s', (_name, sent, known) => {
    expect(names(sent)).toEqual(names(known));
  });
});
