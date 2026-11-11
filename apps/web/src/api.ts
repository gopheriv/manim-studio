import type { CommittedScenePatch, ComponentDefinition, GraphPatch, GraphPatchResult, GraphProposalReview, NodeExplanation, ProjectAsset, ProjectDocument, ProjectGraph, RenderJob, SavedGraphComponent, SavedGraphComponentSummary, SceneConfig, ScenePatchRevision, SearchResult, TimelineEvent, ValidationIssue } from './types';

type EditorSceneRequest = { graph: ProjectGraph; timeline: TimelineEvent[]; scene: SceneConfig; projectId: string; sceneId: string };

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const headers = new Headers(init?.headers);
  if (init?.body instanceof FormData) headers.delete('Content-Type');
  else if (!headers.has('Content-Type')) headers.set('Content-Type', 'application/json');
  const response = await fetch(path, {
    ...init,
    headers,
  });
  if (!response.ok) {
    const body = await response.json().catch(() => null) as { detail?: unknown } | null;
    const detail = Array.isArray(body?.detail)
      ? body.detail.map((entry) => (entry as { message?: string; msg?: string }).message ?? (entry as { msg?: string }).msg ?? String(entry)).join('\n')
      : typeof body?.detail === 'string' ? body.detail : `${response.status} ${response.statusText}`;
    throw new Error(detail);
  }
  if (response.status === 204) return undefined as T;
  return response.json() as Promise<T>;
}

export const api = {
  health: () => request<{ status: string; databaseReady: boolean; manimCE: string | null; ffmpeg: boolean; latex: boolean; components: number; llmConfigured: boolean; semanticRetrievalConfigured: boolean }>('/api/health'),
  components: () => request<ComponentDefinition[]>('/api/components'),
  projects: () => request<ProjectDocument[]>('/api/projects'),
  examples: () => request<ProjectDocument[]>('/api/examples'),
  savedComponents: () => request<SavedGraphComponentSummary[]>('/api/library/components'),
  savedComponent: (id: string) => request<SavedGraphComponent>(`/api/library/components/${id}`),
  createSavedComponent: (component: Pick<SavedGraphComponent, 'name' | 'description' | 'tags' | 'graph' | 'timeline'>) => request<SavedGraphComponent>('/api/library/components', { method: 'POST', body: JSON.stringify(component) }),
  deleteSavedComponent: (id: string) => request<void>(`/api/library/components/${id}`, { method: 'DELETE' }),
  project: (projectId: string) => request<ProjectDocument>(`/api/projects/${projectId}`),
  renders: (projectId: string) => request<RenderJob[]>(`/api/projects/${projectId}/renders`),
  createProject: (project: ProjectDocument) => request<ProjectDocument>('/api/projects', { method: 'POST', body: JSON.stringify(project) }),
  updateProject: (project: ProjectDocument) => request<ProjectDocument>(`/api/projects/${project.id}`, { method: 'PUT', body: JSON.stringify(project) }),
  createScene: (projectId: string, name: string) => request(`/api/projects/${projectId}/scenes`, { method: 'POST', body: JSON.stringify({ name }) }),
  assets: (projectId: string) => request<ProjectAsset[]>(`/api/projects/${projectId}/assets`),
  downloadAsset: async (projectId: string, assetId: string) => {
    const response = await fetch(`/api/projects/${projectId}/assets/${assetId}`);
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
  validate: (graph: unknown, timeline: unknown) => request<{ valid: boolean; issues: ValidationIssue[] }>('/api/graphs/validate', { method: 'POST', body: JSON.stringify({ graph, timeline }) }),
  compile: (graph: unknown, timeline: unknown, scene?: unknown) => request<{ valid: boolean; code?: string | null; issues: ValidationIssue[] }>('/api/graphs/compile', { method: 'POST', body: JSON.stringify({ graph, timeline, scene }) }),
  previewFrame: async (graph: unknown, timeline: unknown, scene: unknown, time: number) => {
    const response = await fetch('/api/graphs/preview-frame', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ graph, timeline, scene, time }),
    });
    if (!response.ok) {
      const body = await response.json().catch(() => null) as { detail?: unknown } | null;
      const detail = Array.isArray(body?.detail)
        ? body.detail.map((entry) => (entry as { msg?: string }).msg ?? String(entry)).join('\n')
        : typeof body?.detail === 'string' ? body.detail : `${response.status} ${response.statusText}`;
      throw new Error(detail);
    }
    return {
      blob: await response.blob(),
      durationMs: Number(response.headers.get('X-Preview-Duration-Ms') ?? 0),
      time: Number(response.headers.get('X-Preview-Time') ?? time),
    };
  },
  render: (projectId: string | null, graph: unknown, timeline: unknown, scene: unknown, sceneId?: string, revision?: string, sceneName?: string) => request<RenderJob>('/api/renders', { method: 'POST', body: JSON.stringify({ projectId, graph, timeline, scene, sceneId, revision, sceneName }) }),
  renderJob: (jobId: string) => request<RenderJob>(`/api/renders/${jobId}`),
  cancelRender: (jobId: string) => request<RenderJob>(`/api/renders/${jobId}/cancel`, { method: 'POST' }),
  logs: (jobId: string) => request<{ logs: string }>(`/api/renders/${jobId}/logs`),
  search: (query: string) => request<SearchResult[]>('/api/ai/search-components', { method: 'POST', body: JSON.stringify({ query, limit: 6 }) }),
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
  proposeGraph: (scene: EditorSceneRequest, mode: 'generate' | 'repair', prompt: string, issues: string[] = []) => request<GraphProposalReview>('/api/ai/proposals', { method: 'POST', body: JSON.stringify({ ...scene, mode, prompt, issues }) }),
  applyGraphPatch: (scene: EditorSceneRequest, patch: GraphPatch) => request<GraphPatchResult>('/api/graph-patches/apply', { method: 'POST', body: JSON.stringify({ ...scene, patch }) }),
  commitGraphPatch: (projectId: string, sceneId: string, expectedUpdatedAt: string, patch: GraphPatch) => request<CommittedScenePatch>(`/api/projects/${projectId}/scenes/${sceneId}/revisions`, { method: 'POST', body: JSON.stringify({ expectedUpdatedAt, patch }) }),
  sceneRevisions: (projectId: string, sceneId: string) => request<ScenePatchRevision[]>(`/api/projects/${projectId}/scenes/${sceneId}/revisions`),
};
