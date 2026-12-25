import { useEffect, useMemo, useRef, useState } from 'react';
import { isTerminalRender, renderStreamCandidates, subscribeCachedRenderEvents, type RenderSubscription } from './renderEvents';
import { useInfiniteQuery, useQueries as useTanstackQueries, useQuery as useTanstackQuery, useQueryClient } from '@tanstack/react-query';
import { api, browserAccountId, setBrowserSession } from '../api';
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
  render: (jobId: string, account?: string | null) => account ? ['render', jobId, account] as const : ['render', jobId] as const,
  renderHistory: (projectId: string | undefined) => ['render-history', projectId] as const,
  projectAssets: (projectId: string | undefined) => ['project-assets', projectId] as const,
  sceneRevisions: (projectId: string, sceneId: string, updatedAt: string) =>
    ['scene-revisions', projectId, sceneId, updatedAt] as const,
  renderManifest: (jobId: string | undefined) => ['render-manifest', jobId] as const,
  visionReview: (jobId: string) => ['vision-review', jobId] as const,
  proposalRun: (runId: string | undefined) => ['proposal-run', runId] as const,
  proposalLayout: (digest: string) => ['proposal-layout', digest] as const,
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
  return useTanstackQuery({
    queryKey: [...queryKeys.projects, 'summaries', browserAccountId()],
    queryFn: ({ signal }) => api.projectSummaries(signal),
    staleTime: 3_000,
  });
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

export function useStudioQueriesRenders(ids: string[], visibleId: string | null, onLogs: (id: string, tail: string) => void) {
  const client = useQueryClient();
  const account = browserAccountId();
  const active = JSON.stringify(renderStreamCandidates(ids, visibleId));
  const candidates = useMemo<string[]>(() => typeof EventSource === 'undefined' ? [] : JSON.parse(active), [active]);
  const streams = useRef(new Map<string, RenderSubscription>());
  const [failed, setFailed] = useState<ReadonlySet<string>>(() => new Set());
  const selected = useRef(visibleId);
  useEffect(() => {
    selected.current = visibleId;
    if (visibleId) streams.current.get(JSON.stringify([account, visibleId]))?.replayLogs();
  }, [visibleId, account]);

  useEffect(() => {
    const pool = streams.current;
    const keys = new Set(candidates.map(id => JSON.stringify([account, id])));
    for (const [key, sub] of pool) if (!keys.has(key)) { sub.close(); pool.delete(key); }
    setFailed(prev => [...prev].some(key => !keys.has(key)) ? new Set([...prev].filter(key => keys.has(key))) : prev);
    for (const id of candidates) {
      const key = JSON.stringify([account, id]);
      if (pool.has(key)) continue;
      const cacheKey = queryKeys.render(id, account);
      const sub = subscribeCachedRenderEvents(client, cacheKey, id, {
        current: () => account === browserAccountId(),
        logs: tail => { if (selected.current === id) onLogs(id, tail); },
        fallback: () => { setFailed(prev => prev.has(key) ? prev : new Set([...prev, key])); },
      });
      pool.set(key, sub);
    }
  }, [account, candidates, client, onLogs]);
  useEffect(() => {
    const pool = streams.current;
    return () => { for (const sub of pool.values()) sub.close(); pool.clear(); };
  }, []);

  return useTanstackQueries({
    queries: ids.map(id => {
      const poll = !candidates.includes(id) || failed.has(JSON.stringify([account, id]));
      return {
        queryKey: queryKeys.render(id, account),
        queryFn: ({ signal }: { signal: AbortSignal }) => api.renderJob(id, signal),
        enabled: poll, staleTime: 0,
        refetchInterval: (q: { state: { data?: RenderJob } }) => poll && !isTerminalRender(q.state.data) ? 900 : false,
      };
    }),
  });
}

export function useStudioQueryAccountStorage() {
  return useQueryWrapper(queryKeys.accountStorage, api.accountStorage, 5_000);
}

export function useStudioQueryRenderHistory(projectId: string | null) {
  return useInfiniteQuery({
    queryKey: [...queryKeys.renderHistory(projectId ?? undefined), browserAccountId()],
    queryFn: ({ pageParam, signal }) => api.renderHistoryPage(projectId!, pageParam, signal),
    initialPageParam: null as string | null,
    getNextPageParam: page => page.nextCursor ?? undefined,
    staleTime: 2_500,
    enabled: Boolean(projectId),
  });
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
