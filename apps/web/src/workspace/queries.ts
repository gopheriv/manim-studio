import { api } from '../api';
import type { RenderJob } from '../types';
import { useQueries as useTanstackQueries, useQuery as useTanstackQuery } from '@tanstack/react-query';

export function useStudioQueryComponents() {
  return useQueryWrapper(['components'], api.components, 30_000);
}

export function useStudioQueryProjects() {
  return useQueryWrapper(['projects'], api.projects, 3_000);
}

export function useStudioQueryExamples() {
  return useQueryWrapper(['examples'], api.examples, 60_000);
}

export function useStudioQuerySavedComponents() {
  return useQueryWrapper(['saved-components'], api.savedComponents, 10_000);
}

export function useStudioQueryHealth() {
  return useQueryWrapper(['health'], api.health, 30_000);
}

/** Renderer availability, checked every 10 seconds so the editor can explain why rendering is unavailable. */
export function useStudioQueryRenderer() {
  return useTanstackQuery({ queryKey: ['renderer'], queryFn: api.renderer, staleTime: 5_000, refetchInterval: 10_000 });
}

export function useStudioQueriesRenders(ids: string[]) {
  return useTanstackQueries({ queries: ids.map((id) => ({
    queryKey: ['render', id],
    queryFn: () => api.renderJob(id),
    staleTime: 0,
    refetchInterval: (query: { state: { data?: RenderJob } }) => query.state.data && ['succeeded', 'failed', 'cancelled'].includes(query.state.data.status) ? false : 900,
  })) });
}

export function useStudioQueryAccountStorage() {
  return useQueryWrapper(['account-storage'], api.accountStorage, 5_000);
}

export function useStudioQueryRenderHistory(projectId: string | undefined) {
  return useQueryWrapper(['render-history', projectId], () => api.renders(projectId!), 2_500, Boolean(projectId));
}

export function useQueryWrapper<T>(key: unknown[], queryFn: () => Promise<T>, staleTime: number, enabled = true) {
  // A tiny indirection keeps query policy next to the workspace while all remote state stays in TanStack Query.
  return useTanstackQuery({ queryKey: key, queryFn, staleTime, enabled, refetchInterval: key[0] === 'render' && enabled ? 900 : false });
}
