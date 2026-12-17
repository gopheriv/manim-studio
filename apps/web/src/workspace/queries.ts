import { useQueries as useTanstackQueries, useQuery as useTanstackQuery } from '@tanstack/react-query';
import { api, setBrowserSession } from '../api';
import type { RenderJob } from '../types';

export const queryKeys = {
  session: ['session'] as const,
  components: ['components'] as const,
  projects: ['projects'] as const,
  examples: ['examples'] as const,
  savedComponents: ['saved-components'] as const,
  health: ['health'] as const,
  renderer: ['renderer'] as const,
  audioCapabilities: ['audio-capabilities'] as const,
  accountStorage: ['account-storage'] as const,
  render: (jobId: string) => ['render', jobId] as const,
  renderHistory: (projectId: string | undefined) => ['render-history', projectId] as const,
  projectAssets: (projectId: string | undefined) => ['project-assets', projectId] as const,
  sceneRevisions: (projectId: string, sceneId: string, updatedAt: string) =>
    ['scene-revisions', projectId, sceneId, updatedAt] as const,
  renderManifest: (jobId: string | undefined) => ['render-manifest', jobId] as const,
  visionReview: (jobId: string) => ['vision-review', jobId] as const,
  proposalRun: (runId: string | undefined) => ['proposal-run', runId] as const,
  proposalCandidate: (jobId: string | undefined) => ['proposal-candidate', jobId] as const,
  pipelineRun: (runId: string | undefined) => ['pipeline-run', runId] as const,
};

export function useStudioQuerySession() {
  return useTanstackQuery({
    queryKey: queryKeys.session,
    queryFn: async () => {
      const session = await api.session();
      setBrowserSession(session);
      return session;
    },
    staleTime: Infinity,
    retry: 0,
  });
}

export function useStudioQueryComponents() {
  return useQueryWrapper(queryKeys.components, api.components, 30_000);
}

export function useStudioQueryProjects() {
  return useQueryWrapper(queryKeys.projects, api.projects, 3_000);
}

export function useStudioQueryExamples() {
  return useQueryWrapper(queryKeys.examples, api.examples, 60_000);
}

export function useStudioQuerySavedComponents() {
  return useQueryWrapper(queryKeys.savedComponents, api.savedComponents, 10_000);
}

export function useStudioQueryHealth() {
  return useQueryWrapper(queryKeys.health, api.health, 30_000);
}

/** Renderer availability, checked every 10 seconds so the editor can explain why rendering is unavailable. */
export function useStudioQueryRenderer() {
  return useTanstackQuery({
    queryKey: queryKeys.renderer,
    queryFn: api.renderer,
    staleTime: 5_000,
    refetchInterval: 10_000,
  });
}

export function useStudioQueryAudioCapabilities() {
  return useQueryWrapper(queryKeys.audioCapabilities, api.audioCapabilities, 60_000);
}

export function useStudioQueriesRenders(ids: string[]) {
  return useTanstackQueries({
    queries: ids.map((id) => ({
      queryKey: queryKeys.render(id),
      queryFn: () => api.renderJob(id),
      staleTime: 0,
      refetchInterval: (query: { state: { data?: RenderJob } }) => (
        query.state.data && ['succeeded', 'failed', 'cancelled'].includes(query.state.data.status) ? false : 900
      ),
    })),
  });
}

export function useStudioQueryAccountStorage() {
  return useQueryWrapper(queryKeys.accountStorage, api.accountStorage, 5_000);
}

export function useStudioQueryRenderHistory(projectId: string | undefined) {
  return useQueryWrapper(queryKeys.renderHistory(projectId), () => api.renders(projectId!), 2_500, Boolean(projectId));
}

export function useStudioQueryAssets(projectId: string | undefined) {
  return useQueryWrapper(queryKeys.projectAssets(projectId), () => api.assets(projectId!), 10_000, Boolean(projectId));
}

export function useStudioQuerySceneRevisions(projectId: string, sceneId: string, updatedAt: string) {
  return useQueryWrapper(
    queryKeys.sceneRevisions(projectId, sceneId, updatedAt),
    () => api.sceneRevisions(projectId, sceneId),
    15_000,
    true,
  );
}

export function useQueryWrapper<T>(
  key: readonly unknown[],
  queryFn: () => Promise<T>,
  staleTime: number,
  enabled = true,
) {
  // Keeps query caching policy centralized next to the workspace while all remote state stays in TanStack Query.
  return useTanstackQuery({ queryKey: key, queryFn, staleTime, enabled });
}
