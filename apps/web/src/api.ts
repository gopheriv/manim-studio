import type { AccountStorage, CommittedScenePatch, ComponentDefinition, EvaluatedScene, GraphPatch, GraphPatchResult, GraphProposalReview, MathFinding, NodeExplanation, ProjectAsset, ProjectDocument, ProjectGraph, RenderJob, RendererStatus, SavedGraphComponent, SavedGraphComponentSummary, SceneConfig, ScenePatchRevision, SearchResult, SourceMapEntry, TimelineEvent, PipelineRun, TwinReport, ValidationIssue, VisionReview, VisionReviewState, VisualReport } from './types';

type EditorSceneRequest = { graph: ProjectGraph; timeline: TimelineEvent[]; scene: SceneConfig; projectId: string; sceneId: string };
export type BrowserSession = { hosted: boolean; account: { id: string; username: string } | null; csrfToken: string | null; signupEnabled?: boolean };

let browserSession: BrowserSession | null = null;

export function setBrowserSession(session: BrowserSession) {
  browserSession = session;
}

export function browserAccountId() {
  return browserSession?.account?.id ?? null;
}

/** Whether this editor works against a hosted server, and as which signed-in account. */
export function browserWorkspace() {
  return { hosted: Boolean(browserSession?.hosted), username: browserSession?.account?.username ?? null };
}

export class ApiError extends Error {
  constructor(message: string, readonly issues: ValidationIssue[], readonly status?: number) {
    super(message);
  }
}

function structuredIssues(detail: unknown): ValidationIssue[] {
  if (!Array.isArray(detail)) return [];
  return detail.filter((entry): entry is ValidationIssue => entry && typeof entry === 'object'
    && typeof entry.code === 'string' && typeof entry.message === 'string');
}

function fetchApi(path: string, init?: RequestInit) {
  const headers = new Headers(init?.headers);
  if (init?.body instanceof FormData) headers.delete('Content-Type');
  else if (!headers.has('Content-Type')) headers.set('Content-Type', 'application/json');
  if (browserSession?.csrfToken && init?.method && !['GET', 'HEAD'].includes(init.method)) {
    headers.set('X-CSRF-Token', browserSession.csrfToken);
  }
  return fetch(path, { ...init, headers, credentials: 'same-origin' });
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetchApi(path, init);
  if (response.status === 401 && browserSession?.account && !path.startsWith('/api/session')) {
    window.location.reload();
  }
  if (!response.ok) {
    const body = await response.json().catch(() => null) as { detail?: unknown } | null;
    const detail = Array.isArray(body?.detail)
      ? body.detail.map((entry) => (entry as { message?: string; msg?: string }).message ?? (entry as { msg?: string }).msg ?? String(entry)).join('\n')
      : typeof body?.detail === 'string' ? body.detail : `${response.status} ${response.statusText}`;
    throw new ApiError(detail, structuredIssues(body?.detail), response.status);
  }
  if (response.status === 204) return undefined as T;
  return response.json() as Promise<T>;
}

export const api = {
  session: () => request<BrowserSession>('/api/session'),
  login: (username: string, password: string) => request<BrowserSession>('/api/session/login', {
    method: 'POST', body: JSON.stringify({ username, password }),
  }),
  logout: () => request<void>('/api/session/logout', { method: 'POST' }),
  /** Set a password from an operator's single-use invite or reset link, and sign in. */
  redeemLink: (token: string, password: string) => request<BrowserSession>('/api/session/redeem', {
    method: 'POST', body: JSON.stringify({ token, password }),
  }),
  signup: (username: string, password: string) => request<BrowserSession>('/api/session/signup', {
    method: 'POST', body: JSON.stringify({ username, password }),
  }),
  logoutEverywhere: () => request<void>('/api/session/logout-everywhere', { method: 'POST' }),
  changePassword: (currentPassword: string, newPassword: string) => request<void>('/api/account/password', {
    method: 'POST', body: JSON.stringify({ currentPassword, newPassword }),
  }),
  deleteAccount: (password: string, confirmUsername: string) => request<void>('/api/account/delete', {
    method: 'POST', body: JSON.stringify({ password, confirmUsername }),
  }),
  accountExportUrl: '/api/account/export',
  health: () => request<{ status: string; databaseReady: boolean; manimCE: string | null; ffmpeg: boolean; latex: boolean; components: number; llmConfigured: boolean; semanticRetrievalConfigured: boolean; llmModel?: string | null; llmModelPreferred?: string | null; llmModelVerified?: boolean | null; reasoningEffort?: string | null }>('/api/health'),
  renderer: () => request<RendererStatus>('/api/renderer'),
  components: () => request<ComponentDefinition[]>('/api/components'),
  projects: () => request<ProjectDocument[]>('/api/projects'),
  examples: () => request<ProjectDocument[]>('/api/examples'),
  savedComponents: () => request<SavedGraphComponentSummary[]>('/api/library/components'),
  savedComponent: (id: string) => request<SavedGraphComponent>(`/api/library/components/${id}`),
  createSavedComponent: (component: Pick<SavedGraphComponent, 'name' | 'description' | 'tags' | 'graph' | 'timeline'>) => request<SavedGraphComponent>('/api/library/components', { method: 'POST', body: JSON.stringify(component) }),
  deleteSavedComponent: (id: string) => request<void>(`/api/library/components/${id}`, { method: 'DELETE' }),
  project: (projectId: string) => request<ProjectDocument>(`/api/projects/${projectId}`),
  deleteProject: (projectId: string) => request<void>(`/api/projects/${projectId}`, { method: 'DELETE' }),
  renders: (projectId: string) => request<RenderJob[]>(`/api/projects/${projectId}/renders`),
  createProject: (project: ProjectDocument) => request<ProjectDocument>('/api/projects', { method: 'POST', body: JSON.stringify(project) }),
  updateProject: (project: ProjectDocument) => request<ProjectDocument>(`/api/projects/${project.id}`, { method: 'PUT', body: JSON.stringify(project) }),
  createScene: (projectId: string, name: string) => request(`/api/projects/${projectId}/scenes`, { method: 'POST', body: JSON.stringify({ name }) }),
  assets: (projectId: string) => request<ProjectAsset[]>(`/api/projects/${projectId}/assets`),
  downloadAsset: async (projectId: string, assetId: string) => {
    const response = await fetchApi(`/api/projects/${projectId}/assets/${assetId}`);
    if (!response.ok) throw new Error(`Could not download project asset (${response.status}).`);
    return response.blob();
  },
  uploadAsset: (projectId: string, file: File) => {
    const body = new FormData();
    body.append('file', file);
    return request<ProjectAsset>(`/api/projects/${projectId}/assets`, { method: 'POST', body });
  },
  deleteAsset: (projectId: string, assetId: string) => request<void>(`/api/projects/${projectId}/assets/${assetId}`, { method: 'DELETE' }),
  assetUrl: (projectId: string, assetId: string) => `/api/projects/${projectId}/assets/${assetId}`,
  validate: (graph: unknown, timeline: unknown) => request<{ valid: boolean; issues: ValidationIssue[]; mathFindings: MathFinding[] }>('/api/graphs/validate', { method: 'POST', body: JSON.stringify({ graph, timeline }) }),
  compile: (input: EditorSceneRequest) => request<{ valid: boolean; code?: string | null; issues: ValidationIssue[]; sourceMap: SourceMapEntry[]; mathFindings: MathFinding[] }>('/api/graphs/compile', { method: 'POST', body: JSON.stringify(input) }),
  evaluate: (graph: ProjectGraph, timeline: TimelineEvent[], scene: SceneConfig, time: number, signal: AbortSignal) =>
    request<EvaluatedScene>('/api/graphs/evaluate', { method: 'POST', signal, body: JSON.stringify({ graph, timeline, scene, time }) }),
  previewFrame: async (graph: unknown, timeline: unknown, scene: unknown, time: number) => {
    const response = await fetchApi('/api/graphs/preview-frame', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ graph, timeline, scene, time }),
    });
    if (!response.ok) {
      const body = await response.json().catch(() => null) as { detail?: unknown } | null;
      const detail = Array.isArray(body?.detail)
        ? body.detail.map((entry) => (entry as { message?: string; msg?: string }).message ?? (entry as { msg?: string }).msg ?? String(entry)).join('\n')
        : typeof body?.detail === 'string' ? body.detail : `${response.status} ${response.statusText}`;
      throw new ApiError(detail, structuredIssues(body?.detail));
    }
    return {
      blob: await response.blob(),
      durationMs: Number(response.headers.get('X-Preview-Duration-Ms') ?? 0),
      time: Number(response.headers.get('X-Preview-Time') ?? time),
    };
  },
  render: async (projectId: string | null, graph: unknown, timeline: unknown, scene: unknown, sceneId?: string, revision?: string, sceneName?: string, approvedRunId?: string) => {
    const submission = {
      method: 'POST', headers: { 'Idempotency-Key': crypto.randomUUID() },
      body: JSON.stringify({ projectId, graph, timeline, scene, sceneId, revision, sceneName, approvedRunId }),
    };
    try {
      return await request<RenderJob>('/api/renders', submission);
    } catch (error) {
      if (!(error instanceof TypeError)) throw error;
      return request<RenderJob>('/api/renders', submission);
    }
  },
  renderJob: (jobId: string) => request<RenderJob>(`/api/renders/${jobId}`),
  deleteRender: (jobId: string) => request<void>(`/api/renders/${jobId}`, { method: 'DELETE' }),
  accountStorage: () => request<AccountStorage>('/api/account/storage'),
  renderManifest: (jobId: string) => request<{ visualReport?: VisualReport | null }>(`/api/renders/${jobId}/manifest`),
  visionReview: (jobId: string) => request<VisionReviewState>(`/api/renders/${jobId}/vision-review`),
  runVisionReview: (jobId: string, objective: string) => request<VisionReview>(`/api/renders/${jobId}/vision-review`, {
    method: 'POST', body: JSON.stringify({ objective }),
  }),
  proposeVisualRepair: (jobId: string, scene: EditorSceneRequest, sourceRevision: string, findingIndex: number) =>
    request<GraphProposalReview>(`/api/renders/${jobId}/visual-repair`, { method: 'POST', body: JSON.stringify({ ...scene, sourceRevision, findingIndex }) }),
  cancelRender: (jobId: string) => request<RenderJob>(`/api/renders/${jobId}/cancel`, { method: 'POST' }),
  logs: (jobId: string) => request<{ logs: string }>(`/api/renders/${jobId}/logs`),
  search: (query: string) => request<SearchResult[]>('/api/ai/search-components', { method: 'POST', body: JSON.stringify({ query, limit: 6, includeDependencies: true }) }),
  suggestAnimation: (prompt: string) => request<{ suggestions: SearchResult[] }>('/api/ai/suggest-animation', { method: 'POST', body: JSON.stringify({ prompt, limit: 6 }) }),
  explainNode: (componentId: string, parameters: Record<string, unknown>, question = '') => request<NodeExplanation>('/api/ai/explain-node', { method: 'POST', body: JSON.stringify({ componentId, parameters, question }) }),
  reindex: (options?: { includeUpstream?: boolean; maxPages?: number }) => request<{
    records: number;
    components: number;
    sources: number;
    semanticEnabled: boolean;
    vectorsIndexed: number;
    upstreamVersion: string | null;
    upstreamPagesDiscovered: number;
    upstreamPagesFetched: number;
    upstreamPagesFailed: number;
    upstreamPagesSkipped: number;
  }>('/api/ai/reindex', {
    method: 'POST',
    ...(options ? { body: JSON.stringify(options) } : {}),
  }),
  proposeGraph: (scene: EditorSceneRequest, mode: 'generate' | 'repair', prompt: string, issues: ValidationIssue[], runId: string, signal: AbortSignal) => request<GraphProposalReview>('/api/ai/proposals', { method: 'POST', body: JSON.stringify({ ...scene, mode, prompt, issues }), headers: { 'X-Proposal-Run-ID': runId }, signal }),
  stopProposal: (runId: string, status: 'cancelled' | 'superseded') => request<{ status: string }>(`/api/ai/proposal-runs/${runId}/stop`, { method: 'POST', body: JSON.stringify({ status }), keepalive: true }),
  rejectProposal: (runId: string) => request<{ status: 'rejected' }>(`/api/ai/proposal-runs/${runId}/reject`, { method: 'POST' }),
  proposalRun: (runId: string, signal?: AbortSignal) => request<{
    id: string; status: string; projectId: string | null; sceneId: string | null;
    proposal: GraphProposalReview | null; repairRunId: string | null; candidateRender: RenderJob | null;
  }>(`/api/ai/proposal-runs/${runId}`, { signal }),
  renderProposal: (runId: string) => request<RenderJob>(`/api/ai/proposal-runs/${runId}/render`, { method: 'POST' }),
  repairProposalCandidate: (runId: string, scene: EditorSceneRequest, sourceRevision: string, findingIndex: number) =>
    request<GraphProposalReview>(`/api/ai/proposal-runs/${runId}/repair-candidate`, { method: 'POST', body: JSON.stringify({ ...scene, sourceRevision, findingIndex }) }),
  applyGraphPatch: (scene: EditorSceneRequest, patch: GraphPatch, proposalRunId?: string) => request<GraphPatchResult>('/api/graph-patches/apply', { method: 'POST', body: JSON.stringify({ ...scene, patch, proposalRunId }) }),
  commitGraphPatch: (projectId: string, sceneId: string, expectedUpdatedAt: string, patch: GraphPatch, proposalRunId?: string) => request<CommittedScenePatch>(`/api/projects/${projectId}/scenes/${sceneId}/revisions`, { method: 'POST', body: JSON.stringify({ expectedUpdatedAt, patch, proposalRunId }) }),
  sceneRevisions: (projectId: string, sceneId: string) => request<ScenePatchRevision[]>(`/api/projects/${projectId}/scenes/${sceneId}/revisions`),
  // runId makes the start idempotent: retrying with the same ID returns the same run instead of starting another.
  startPipeline: (scene: EditorSceneRequest, prompt: string, runId: string) => request<PipelineRun>('/api/ai/pipeline-runs', { method: 'POST', body: JSON.stringify({ ...scene, prompt, runId }) }),
  pipelineRun: (runId: string, signal?: AbortSignal) => request<PipelineRun>(`/api/ai/proposal-runs/${runId}`, { signal }),
  checkTwin: (graph: ProjectGraph, timeline: TimelineEvent[], scene: SceneConfig) => request<TwinReport>('/api/graphs/twin', { method: 'POST', body: JSON.stringify({ graph, timeline, scene }) }),
  checkModel: () => request<{ llmModel: string | null; llmModelPreferred: string | null; llmModelVerified: boolean | null; reasoningEffort: string | null; source: string; detail: string }>('/api/ai/model'),
};
