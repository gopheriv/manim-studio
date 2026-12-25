import type {
  AudioCapabilities,
  AudioProbe,
  ComponentDefinition,
  HealthStatus,
  ProjectAsset,
  ProjectDocument,
  ProjectSummary,
  RendererConfigUpdateRequest,
  RendererConnectionTestRequest,
  RendererConnectionTestResponse,
  RenderJob,
  RendererStatus,
  SavedGraphComponent,
  SavedGraphComponentSummary,
  SceneDocument,
  TtsSynthesizeRequest,
  TtsSynthesizeResponse,
} from '../types';
import { fetchChecked, request } from './client';

export const projectsApi = {
  health: () => request<HealthStatus>('/api/health'),
  renderer: () => request<RendererStatus>('/api/renderer'),
  /** Tries the graphics card and the video encoder again, for example after a driver update. */
  testRenderer: () => request<RendererStatus>('/api/renderer?refresh=true'),
  updateRendererConfig: (config: RendererConfigUpdateRequest) =>
    request<RendererStatus>('/api/renderer/config', { method: 'PUT', body: JSON.stringify(config) }),
  testRendererConnection: (payload: RendererConnectionTestRequest) =>
    request<RendererConnectionTestResponse>('/api/renderer/test', { method: 'POST', body: JSON.stringify(payload) }),
  audioCapabilities: () => request<AudioCapabilities>('/api/audio/capabilities'),
  synthesizeVoiceover: (projectId: string, payload: TtsSynthesizeRequest) =>
    request<TtsSynthesizeResponse>(`/api/projects/${projectId}/audio/tts`, { method: 'POST', body: JSON.stringify(payload) }),
  /** `bars` is how many loudness samples to return, 48 unless given. */
  probeAudioAsset: (projectId: string, assetId: string, signal?: AbortSignal, bars?: number) =>
    request<AudioProbe>(`/api/projects/${projectId}/assets/${assetId}/probe${bars ? `?bars=${bars}` : ''}`, { signal }),
  components: () => request<ComponentDefinition[]>('/api/components'),
  projects: () => request<ProjectDocument[]>('/api/projects'),
  projectSummaries: (signal?: AbortSignal) => request<ProjectSummary[]>('/api/projects?summary=true', { signal }),
  examples: () => request<ProjectDocument[]>('/api/examples'),
  savedComponents: () => request<SavedGraphComponentSummary[]>('/api/library/components'),
  savedComponent: (id: string) => request<SavedGraphComponent>(`/api/library/components/${id}`),
  createSavedComponent: (component: Pick<SavedGraphComponent, 'name' | 'description' | 'tags' | 'graph' | 'timeline' | 'macro'>) =>
    request<SavedGraphComponent>('/api/library/components', { method: 'POST', body: JSON.stringify(component) }),
  deleteSavedComponent: (id: string) => request<void>(`/api/library/components/${id}`, { method: 'DELETE' }),
  project: (projectId: string, signal?: AbortSignal) => request<ProjectDocument>(`/api/projects/${projectId}`, { signal }),
  deleteProject: (projectId: string) => request<void>(`/api/projects/${projectId}`, { method: 'DELETE' }),
  renders: (projectId: string) => request<RenderJob[]>(`/api/projects/${projectId}/renders`),
  createProject: (project: ProjectDocument) => request<ProjectDocument>('/api/projects', { method: 'POST', body: JSON.stringify(project) }),
  updateProject: (project: ProjectDocument) => request<ProjectDocument>(`/api/projects/${project.id}`, { method: 'PUT', body: JSON.stringify(project) }),
  createScene: (projectId: string, name: string) => request<SceneDocument>(`/api/projects/${projectId}/scenes`, { method: 'POST', body: JSON.stringify({ name }) }),
  assets: (projectId: string) => request<ProjectAsset[]>(`/api/projects/${projectId}/assets`),
  downloadAsset: async (projectId: string, assetId: string) => {
    const response = await fetchChecked(`/api/projects/${projectId}/assets/${assetId}`);
    return response.blob();
  },
  uploadAsset: (projectId: string, file: File) => {
    const body = new FormData();
    body.append('file', file);
    return request<ProjectAsset>(`/api/projects/${projectId}/assets`, { method: 'POST', body });
  },
  deleteAsset: (projectId: string, assetId: string) => request<void>(`/api/projects/${projectId}/assets/${assetId}`, { method: 'DELETE' }),
  assetUrl: (projectId: string, assetId: string) => `/api/projects/${projectId}/assets/${assetId}`,
};
