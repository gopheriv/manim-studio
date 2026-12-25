import type {
  AudioClip,
  BackendChoice,
  CompileGraphResponse,
  EditorSceneRequest,
  EvaluatedScene,
  FormulaEngine,
  GraphProposalReview,
  PreviewFrameResult,
  ProjectGraph,
  RenderJob,
  RenderLogsResponse,
  RenderManifestResponse,
  SceneConfig,
  TimelineEvent,
  TimeRange,
  TwinReport,
  ValidateGraphResponse,
  VisionReview,
  VisionReviewState,
} from '../types';
import { fetchChecked, request } from './client';

export const rendersApi = {
  renderHistoryPage: async (projectId: string, cursor: string | null, signal?: AbortSignal) => {
    const query = cursor === null ? '' : '?' + new URLSearchParams({ cursor });
    const response = await fetchChecked(`/api/projects/${encodeURIComponent(projectId)}/renders${query}`, { signal });
    return { jobs: await response.json() as RenderJob[], nextCursor: response.headers.get('X-Next-Cursor') };
  },
  validate: (graph: ProjectGraph, timeline: TimelineEvent[]) =>
    request<ValidateGraphResponse>('/api/graphs/validate', { method: 'POST', body: JSON.stringify({ graph, timeline }) }),
  compile: (input: EditorSceneRequest) =>
    request<CompileGraphResponse>('/api/graphs/compile', { method: 'POST', body: JSON.stringify(input) }),
  evaluate: (graph: ProjectGraph, timeline: TimelineEvent[], scene: SceneConfig, time: number, signal?: AbortSignal) =>
    request<EvaluatedScene>('/api/graphs/evaluate', { method: 'POST', signal, body: JSON.stringify({ graph, timeline, scene, time }) }),
  evaluateBatch: (graph: ProjectGraph, timeline: TimelineEvent[], scene: SceneConfig, times: number[], signal?: AbortSignal) =>
    request<{ frames: EvaluatedScene[] }>('/api/graphs/evaluate-batch', {
      method: 'POST', signal, body: JSON.stringify({ graph, timeline, scene, times }),
    }),
  /** Frames of a scene the server has just evaluated, named by its digest: nothing but a few numbers is sent. */
  evaluateKnown: (digest: string, times: number[], signal?: AbortSignal) =>
    request<{ frames: EvaluatedScene[] }>('/api/graphs/evaluate-digest', { method: 'POST', signal, body: JSON.stringify({ digest, times }) }),
  previewFrame: async (
    graph: ProjectGraph,
    timeline: TimelineEvent[],
    scene: SceneConfig,
    time: number,
    rendererBackend?: BackendChoice,
    formulas?: FormulaEngine,
    scope?: { projectId: string; sceneId: string },
  ): Promise<PreviewFrameResult> => {
    const response = await fetchChecked('/api/graphs/preview-frame', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        graph,
        timeline,
        scene,
        time,
        ...(rendererBackend ? { rendererBackend } : {}),
        ...(formulas ? { formulas } : {}),
        ...scope,
      }),
    });
    return {
      blob: await response.blob(),
      durationMs: Number(response.headers.get('X-Preview-Duration-Ms') ?? 0),
      time: Number(response.headers.get('X-Preview-Time') ?? time),
    };
  },
  render: async (
    projectId: string | null,
    graph: ProjectGraph,
    timeline: TimelineEvent[],
    scene: SceneConfig,
    sceneId?: string,
    revision?: string,
    sceneName?: string,
    approvedRunId?: string,
    options?: { audioTracks?: AudioClip[]; rendererBackend?: BackendChoice; formulas?: FormulaEngine; renderRange?: TimeRange },
  ) => {
    const submission: RequestInit = {
      method: 'POST',
      headers: { 'Idempotency-Key': crypto.randomUUID() },
      body: JSON.stringify({
        projectId,
        graph,
        timeline,
        scene,
        sceneId,
        revision,
        sceneName,
        approvedRunId,
        ...(options?.audioTracks?.length ? { audioTracks: options.audioTracks } : {}),
        ...(options?.rendererBackend ? { rendererBackend: options.rendererBackend } : {}),
        ...(options?.formulas ? { formulas: options.formulas } : {}),
        ...(options?.renderRange ? { renderRange: options.renderRange } : {}),
      }),
    };
    try {
      return await request<RenderJob>('/api/renders', submission);
    } catch (error) {
      if (!(error instanceof TypeError)) throw error;
      return request<RenderJob>('/api/renders', submission);
    }
  },
  subtitlesUrl: (jobId: string, format: 'srt' | 'vtt' = 'srt') => `/api/renders/${jobId}/subtitles.${format}`,
  renderJob: (jobId: string, signal?: AbortSignal) => request<RenderJob>(`/api/renders/${encodeURIComponent(jobId)}`, { signal }),
  deleteRender: (jobId: string) => request<void>(`/api/renders/${jobId}`, { method: 'DELETE' }),
  renderManifest: (jobId: string) => request<RenderManifestResponse>(`/api/renders/${jobId}/manifest`),
  visionReview: (jobId: string) => request<VisionReviewState>(`/api/renders/${jobId}/vision-review`),
  runVisionReview: (jobId: string, objective: string) => request<VisionReview>(`/api/renders/${jobId}/vision-review`, {
    method: 'POST',
    body: JSON.stringify({ objective }),
  }),
  proposeVisualRepair: (jobId: string, scene: EditorSceneRequest, sourceRevision: string, findingIndex: number) =>
    request<GraphProposalReview>(`/api/renders/${jobId}/visual-repair`, {
      method: 'POST',
      body: JSON.stringify({ ...scene, sourceRevision, findingIndex }),
    }),
  cancelRender: (jobId: string) => request<RenderJob>(`/api/renders/${jobId}/cancel`, { method: 'POST' }),
  logs: (jobId: string) => request<RenderLogsResponse>(`/api/renders/${jobId}/logs`),
  checkTwin: (graph: ProjectGraph, timeline: TimelineEvent[], scene: SceneConfig) =>
    request<TwinReport>('/api/graphs/twin', { method: 'POST', body: JSON.stringify({ graph, timeline, scene }) }),
};
