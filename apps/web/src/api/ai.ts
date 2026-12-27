import type {
  CommittedScenePatch,
  EditorSceneRequest,
  GraphPatch,
  GraphPatchResult,
  GraphProposalReview,
  ModelCheckResponse,
  NodeExplanation,
  PipelineRun,
  ProposalRunStatus,
  ReindexKnowledgeOptions,
  ReindexKnowledgeResponse,
  RenderJob,
  ScenePatchRevision,
  SearchResult,
  ValidationIssue,
} from '../types';
import { request } from './client';
import { fromServer } from './projects';

export const aiApi = {
  search: (query: string) => request<SearchResult[]>('/api/ai/search-components', {
    method: 'POST',
    body: JSON.stringify({ query, limit: 6, includeDependencies: true }),
  }),
  suggestAnimation: (prompt: string) => request<{ suggestions: SearchResult[] }>('/api/ai/suggest-animation', {
    method: 'POST',
    body: JSON.stringify({ prompt, limit: 6 }),
  }),
  explainNode: (componentId: string, parameters: Record<string, unknown>, question = '') =>
    request<NodeExplanation>('/api/ai/explain-node', {
      method: 'POST',
      body: JSON.stringify({ componentId, parameters, question }),
    }),
  reindex: (options?: ReindexKnowledgeOptions) => request<ReindexKnowledgeResponse>('/api/ai/reindex', {
    method: 'POST',
    ...(options ? { body: JSON.stringify(options) } : {}),
  }),
  proposeGraph: (
    scene: EditorSceneRequest,
    mode: 'generate' | 'repair',
    prompt: string,
    issues: ValidationIssue[],
    runId: string,
    signal: AbortSignal,
  ) => request<GraphProposalReview>('/api/ai/proposals', {
    method: 'POST',
    body: JSON.stringify({ ...scene, mode, prompt, issues }),
    headers: { 'X-Proposal-Run-ID': runId },
    signal,
  }),
  stopProposal: (runId: string, status: 'cancelled' | 'superseded') =>
    request<{ status: string }>(`/api/ai/proposal-runs/${runId}/stop`, {
      method: 'POST',
      body: JSON.stringify({ status }),
      keepalive: true,
    }),
  rejectProposal: (runId: string) =>
    request<{ status: 'rejected' }>(`/api/ai/proposal-runs/${runId}/reject`, { method: 'POST' }),
  proposalRun: (runId: string, signal?: AbortSignal) =>
    request<ProposalRunStatus>(`/api/ai/proposal-runs/${runId}`, { signal }),
  renderProposal: (runId: string) =>
    request<RenderJob>(`/api/ai/proposal-runs/${runId}/render`, { method: 'POST' }),
  repairProposalCandidate: (runId: string, scene: EditorSceneRequest, sourceRevision: string, findingIndex: number) =>
    request<GraphProposalReview>(`/api/ai/proposal-runs/${runId}/repair-candidate`, {
      method: 'POST',
      body: JSON.stringify({ ...scene, sourceRevision, findingIndex }),
    }),
  applyGraphPatch: (scene: EditorSceneRequest, patch: GraphPatch, proposalRunId?: string) =>
    request<GraphPatchResult>('/api/graph-patches/apply', {
      method: 'POST',
      body: JSON.stringify({ ...scene, patch, proposalRunId }),
    }),
  commitGraphPatch: async (projectId: string, sceneId: string, expectedUpdatedAt: string, patch: GraphPatch, proposalRunId?: string) => {
    const committed = await request<CommittedScenePatch>(`/api/projects/${projectId}/scenes/${sceneId}/revisions`, {
      method: 'POST',
      body: JSON.stringify({ expectedUpdatedAt, patch, proposalRunId }),
    });
    return { ...committed, project: fromServer(committed.project) };
  },
  sceneRevisions: (projectId: string, sceneId: string) =>
    request<ScenePatchRevision[]>(`/api/projects/${projectId}/scenes/${sceneId}/revisions`),
  // runId makes the start idempotent: retrying with the same ID returns the same run instead of starting another.
  startPipeline: (scene: EditorSceneRequest, prompt: string, runId: string) =>
    request<PipelineRun>('/api/ai/pipeline-runs', {
      method: 'POST',
      body: JSON.stringify({ ...scene, prompt, runId }),
    }),
  pipelineRun: (runId: string, signal?: AbortSignal) =>
    request<PipelineRun>(`/api/ai/proposal-runs/${runId}`, { signal }),
  checkModel: () => request<ModelCheckResponse>('/api/ai/model'),
};
