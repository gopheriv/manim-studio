import { useCallback, useEffect, useMemo, useRef, useState, type FormEvent, type RefObject } from 'react';
import { api, ApiError } from '../api';
import { isPipelineActive } from '../workspace/pipelineStatus';
import { forgetProposalRun, readProposalRun, rememberProposalRun } from '../proposalRecovery';
import { proposalBaseIdentity, proposalRecoveryRevision, sameSceneRevision, type SceneRevisionIdentity } from '../sceneRevision';
import { useStudio } from '../store';
import type {
  GraphProposalReview,
  NodeExplanation,
  PipelineRun,
  ProjectDocument,
  ProjectGraph,
  RenderJob,
  SearchResult,
  StudioNode,
  ValidationIssue,
  VisualFinding,
} from '../types';
import { captureProposalIdentity, captureSceneIdentity, proposalScene, sceneIdForDraft } from '../workspace/projectDocuments';
import type { DockTab, WorkspaceMessage } from '../workspace/types';
import type { PipelineApproval } from './useRenderAndPreview';

type WatchedRun = {
  id: string;
  identity: SceneRevisionIdentity;
  recovery: SceneRevisionIdentity;
  mode: 'recovery' | 'pipeline';
};

export function useAiOrchestration({
  booted,
  currentGraph,
  currentIdentity,
  currentSceneId,
  activeDraftKeyRef,
  latestDraftProjectRef,
  compileIssues,
  job,
  renderIdentity,
  renderStale,
  persistCurrentDraft,
  setMessage,
  setDockTab,
}: {
  booted: boolean;
  currentGraph: ProjectGraph;
  currentIdentity: SceneRevisionIdentity;
  currentSceneId: string;
  activeDraftKeyRef: RefObject<string | null>;
  latestDraftProjectRef: RefObject<ProjectDocument | null>;
  compileIssues: ValidationIssue[];
  job: RenderJob | null;
  renderIdentity?: SceneRevisionIdentity;
  renderStale: boolean;
  persistCurrentDraft: () => void;
  setMessage: (message: WorkspaceMessage | null) => void;
  setDockTab: (tab: DockTab) => void;
}) {
  const nodes = useStudio((state) => state.nodes);
  const markSaved = useStudio((state) => state.markSaved);

  const [assistantQuery, setAssistantQuery] = useState('');
  const [assistantResults, setAssistantResults] = useState<SearchResult[]>([]);
  const [assistantLoading, setAssistantLoading] = useState(false);
  const [explainingNodeId, setExplainingNodeId] = useState<string | null>(null);
  const [nodeExplanation, setNodeExplanation] = useState<{
    nodeId: string;
    parameters: Record<string, unknown>;
    value: NodeExplanation;
  } | null>(null);
  const [assistantGenerating, setAssistantGenerating] = useState(false);
  const [assistantRepairing, setAssistantRepairing] = useState(false);
  const [assistantReindexing, setAssistantReindexing] = useState(false);
  const [hasDirectProposalInFlight, setHasDirectProposalInFlight] = useState(false);
  const startingPipelineRef = useRef(false);
  const mountedRef = useRef(true);
  const pendingProposal = useRef<{ id: string; identity: SceneRevisionIdentity; controller: AbortController } | null>(null);
  const [proposal, setProposal] = useState<{ review: GraphProposalReview; identity: SceneRevisionIdentity } | null>(null);
  const [proposalDecision, setProposalDecision] = useState<'apply' | 'reject' | null>(null);
  const [pipelineRun, setPipelineRun] = useState<PipelineRun | null>(null);
  const [watchedRun, setWatchedRun] = useState<WatchedRun | null>(null);
  const [pipelineApproval, setPipelineApproval] = useState<PipelineApproval | null>(null);

  // A patch can write the editor layout. Rendered media does not depend on it.
  const trackProposalBase = Boolean(proposal || watchedRun || pipelineApproval || assistantGenerating || assistantRepairing);
  const proposalIdentity = useMemo(() => trackProposalBase
    ? proposalBaseIdentity(currentIdentity, currentGraph) : currentIdentity, [trackProposalBase, currentIdentity, currentGraph]);

  const approvedPipeline = pipelineApproval
    && pipelineApproval.runId === pipelineRun?.id
    && sameSceneRevision(pipelineApproval.identity, proposalIdentity)
    ? pipelineApproval
    : null;

  // Permanently clear lesson approval whenever any store edit or scene switch diverges from the approved revision.
  useEffect(() => {
    if (!pipelineApproval) return;
    return useStudio.subscribe((state) => {
      const latestSceneId = sceneIdForDraft(latestDraftProjectRef.current, activeDraftKeyRef.current);
      const latestIdentity = captureProposalIdentity(state, activeDraftKeyRef.current, latestSceneId);
      if (!sameSceneRevision(pipelineApproval.identity, latestIdentity)) {
        setPipelineApproval(null);
      }
    });
  }, [activeDraftKeyRef, latestDraftProjectRef, pipelineApproval]);

  const stopPendingProposal = useCallback((status: 'cancelled' | 'superseded') => {
    const run = pendingProposal.current;
    if (!run) return;
    pendingProposal.current = null;
    run.controller.abort();
    forgetProposalRun(run.identity, run.id);
    setHasDirectProposalInFlight(false);
    setAssistantGenerating(false);
    setAssistantRepairing(false);
    setWatchedRun(null);
    setMessage({
      kind: 'success',
      text: status === 'cancelled' ? 'Proposal cancelled.' : 'The scene changed. The pending proposal was discarded.',
    });
    void api.stopProposal(run.id, status).catch(() => undefined);
  }, [setMessage]);

  useEffect(() => {
    const run = pendingProposal.current;
    if (run && !sameSceneRevision(run.identity, proposalIdentity)) stopPendingProposal('superseded');
  }, [proposalIdentity, stopPendingProposal]);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      const run = pendingProposal.current;
      if (!run) return;
      pendingProposal.current = null;
      run.controller.abort();
    };
  }, []);

  const { projectId: recoveryProjectId, sceneId: recoverySceneId, revision: editorRevision } = currentIdentity;

  // Reconnect to any in-flight or ready proposal run persisted in sessionStorage across reloads.
  useEffect(() => {
    if (!booted || pendingProposal.current) return;
    const content = { projectId: recoveryProjectId, sceneId: recoverySceneId, revision: editorRevision };
    let identity = content;
    let recovery = content;
    const id = readProposalRun(content, () => {
      // A refreshed tab only needs the full legacy digest if a run actually exists for this scene.
      const snapshot = proposalScene(useStudio.getState(), content);
      identity = proposalBaseIdentity(content, snapshot.graph);
      recovery = { ...content, revision: proposalRecoveryRevision(recoveryProjectId, recoverySceneId, snapshot.graph, snapshot.timeline, snapshot.scene) };
      return recovery.revision;
    });
    if (!id) return;
    setAssistantGenerating(true);
    setDockTab('AI Search');
    setWatchedRun({ id, identity, recovery, mode: 'recovery' });
  }, [booted, editorRevision, recoveryProjectId, recoverySceneId, setDockTab]);

  // Unified polling lifecycle for both reconnected proposal runs and active AI animation pipelines.
  useEffect(() => {
    if (!watchedRun) return;
    const run = { id: watchedRun.id, identity: watchedRun.identity, controller: new AbortController() };
    pendingProposal.current = run;
    let timer: number | undefined;
    let failures = 0;

    const finish = () => {
      if (pendingProposal.current === run) pendingProposal.current = null;
      setAssistantGenerating(false);
      setWatchedRun((current) => current === watchedRun ? null : current);
    };

    const poll = async () => {
      try {
        let status = await api.pipelineRun(run.id, run.controller.signal);
        if (pendingProposal.current !== run) return;
        failures = 0;
        if (watchedRun.mode === 'recovery' && status.status === 'superseded' && status.repairRunId) {
          status = await api.pipelineRun(status.repairRunId, run.controller.signal);
          if (pendingProposal.current !== run) return;
        }
        if (watchedRun.mode === 'recovery' && (status.projectId !== run.identity.projectId || status.sceneId !== run.identity.sceneId)) {
          forgetProposalRun(run.identity, run.id);
          finish();
          return;
        }
        if (watchedRun.mode === 'pipeline' || status.mode === 'pipeline') {
          setPipelineRun(status);
        }
        if (status.status === 'ready_for_review' && status.proposal) {
          if (watchedRun.mode === 'recovery') rememberProposalRun(watchedRun.recovery, status.id);
          setProposal({ review: { ...status.proposal, runId: status.id }, identity: run.identity });
          setAssistantResults(status.proposal.retrievedComponents);
          finish();
          return;
        }
        if (isPipelineActive(status.status)) {
          timer = window.setTimeout(() => void poll(), 1000);
          return;
        }
        forgetProposalRun(watchedRun.mode === 'pipeline' ? watchedRun.recovery : run.identity, run.id);
        if (watchedRun.mode === 'recovery') {
          if (status.status === 'failed' || status.status === 'budget_exhausted') {
            setMessage({
              kind: 'error',
              text: status.status === 'failed'
                ? 'The interrupted proposal failed. You can request a new proposal.'
                : status.failureStatus === 408
                  ? 'The interrupted proposal timed out. You can request a new proposal.'
                  : 'The interrupted proposal used its budget. You can request a new proposal.',
            });
          }
        } else if (status.status !== 'cancelled' && status.status !== 'superseded') {
          setMessage({
            kind: 'error',
            text: status.pipeline?.error ?? (
              status.status === 'budget_exhausted'
                ? status.failureStatus === 408
                  ? 'The animation run timed out before a candidate was ready.'
                  : 'The animation run used its model budget.'
                : 'The animation run stopped before a candidate was ready.'
            ),
          });
        }
        finish();
      } catch (error) {
        if (pendingProposal.current !== run || run.controller.signal.aborted) return;
        if (watchedRun.mode === 'recovery') {
          if (error instanceof ApiError && error.status === 404 && ++failures < 3) {
            timer = window.setTimeout(() => void poll(), 1000);
            return;
          }
          if (error instanceof ApiError && error.status === 404) forgetProposalRun(run.identity, run.id);
          else setMessage({ kind: 'error', text: 'Could not reconnect to the proposal. Refresh to try again.' });
          finish();
          return;
        }
        if (++failures < 5) {
          timer = window.setTimeout(() => void poll(), 2000);
          return;
        }
        setMessage({ kind: 'error', text: error instanceof Error ? error.message : 'Lost contact with the animation run.' });
        finish();
      }
    };

    void poll();
    return () => {
      window.clearTimeout(timer);
      run.controller.abort();
      if (pendingProposal.current === run) pendingProposal.current = null;
    };
  }, [setMessage, watchedRun]);

  const runSearch = useCallback(async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!assistantQuery.trim()) return;
    setAssistantLoading(true);
    try {
      setAssistantResults(await api.search(assistantQuery));
    } catch (error) {
      setMessage({ kind: 'error', text: error instanceof Error ? error.message : 'Component retrieval failed.' });
    } finally {
      setAssistantLoading(false);
    }
  }, [assistantQuery, setMessage]);

  const suggestAnimations = useCallback(async () => {
    if (!assistantQuery.trim()) return;
    setAssistantLoading(true);
    try {
      const result = await api.suggestAnimation(assistantQuery);
      setAssistantResults(result.suggestions);
      if (!result.suggestions.length) setMessage({ kind: 'error', text: 'No registered animation blocks matched that request.' });
    } catch (error) {
      setMessage({ kind: 'error', text: error instanceof Error ? error.message : 'Animation suggestions failed.' });
    } finally {
      setAssistantLoading(false);
    }
  }, [assistantQuery, setMessage]);

  const explainNode = useCallback(async (node: StudioNode) => {
    setExplainingNodeId(node.id);
    setNodeExplanation(null);
    try {
      const value = await api.explainNode(node.data.componentId, node.data.parameters);
      setNodeExplanation({ nodeId: node.id, parameters: structuredClone(node.data.parameters), value });
    } catch (error) {
      setMessage({ kind: 'error', text: error instanceof Error ? error.message : 'Node explanation failed.' });
    } finally {
      setExplainingNodeId(null);
    }
  }, [setMessage]);

  const reindexKnowledge = useCallback(async (includeUpstream = false) => {
    setAssistantReindexing(true);
    setMessage(null);
    try {
      const status = await api.reindex(includeUpstream ? { includeUpstream: true, maxPages: 800 } : undefined);
      if (assistantQuery.trim()) setAssistantResults(await api.search(assistantQuery));
      setMessage({
        kind: 'success',
        text: includeUpstream
          ? `ManimCE ${status.upstreamVersion ?? ''}: downloaded ${status.upstreamPagesFetched}/${status.upstreamPagesDiscovered} manual pages; ${status.upstreamPagesFailed} failed and ${status.upstreamPagesSkipped} skipped. ${status.semanticEnabled ? `Updated ${status.vectorsIndexed} vectors.` : `Indexed ${status.records} records locally.`}`
          : status.semanticEnabled
            ? `Indexed ${status.records} knowledge records; updated ${status.vectorsIndexed} vectors.`
            : `Reloaded ${status.records} knowledge records. Add embedding and Qdrant settings to enable semantic search.`,
      });
    } catch (error) {
      setMessage({ kind: 'error', text: error instanceof Error ? error.message : 'Knowledge indexing failed.' });
    } finally {
      setAssistantReindexing(false);
    }
  }, [assistantQuery, setMessage]);

  const requestProposal = useCallback(async (mode: 'generate' | 'repair', prompt: string, issues: ValidationIssue[]) => {
    if (pendingProposal.current || startingPipelineRef.current || assistantGenerating || assistantRepairing || proposalDecision) return;
    persistCurrentDraft();
    const state = useStudio.getState();
    const identity = captureProposalIdentity(state, activeDraftKeyRef.current, currentSceneId);
    const run = { id: crypto.randomUUID(), identity, controller: new AbortController() };
    pendingProposal.current = run;
    setHasDirectProposalInFlight(true);
    const snapshot = proposalScene(state, identity);
    rememberProposalRun({
      ...identity,
      revision: proposalRecoveryRevision(identity.projectId, identity.sceneId, snapshot.graph, snapshot.timeline, snapshot.scene),
    }, run.id);
    const setPending = mode === 'generate' ? setAssistantGenerating : setAssistantRepairing;
    setPending(true);
    setMessage(null);
    setDockTab('AI Search');
    try {
      const result = await api.proposeGraph(snapshot, mode, prompt, issues, run.id, run.controller.signal);
      if (pendingProposal.current !== run) return;
      const latestSceneId = sceneIdForDraft(latestDraftProjectRef.current, activeDraftKeyRef.current);
      const latest = captureProposalIdentity(useStudio.getState(), activeDraftKeyRef.current, latestSceneId);
      if (!sameSceneRevision(identity, latest)) {
        stopPendingProposal('superseded');
        return;
      }
      setProposal({ review: result, identity });
      if (!result.runId) forgetProposalRun(identity, run.id);
      if (mode === 'generate') setAssistantResults(result.retrievedComponents);
    } catch (error) {
      if (pendingProposal.current === run) {
        if (error instanceof ApiError) forgetProposalRun(identity, run.id);
        setMessage({ kind: 'error', text: error instanceof Error ? error.message : 'Proposal request failed.' });
      }
    } finally {
      if (pendingProposal.current === run) {
        pendingProposal.current = null;
        setHasDirectProposalInFlight(false);
        setPending(false);
      }
    }
  }, [
    activeDraftKeyRef,
    assistantGenerating,
    assistantRepairing,
    currentSceneId,
    latestDraftProjectRef,
    persistCurrentDraft,
    proposalDecision,
    setDockTab,
    setMessage,
    stopPendingProposal,
  ]);

  const createAnimation = useCallback(async () => {
    const prompt = assistantQuery.trim();
    if (prompt.length < 5 || pendingProposal.current || startingPipelineRef.current || assistantGenerating || assistantRepairing || proposalDecision) {
      return;
    }
    startingPipelineRef.current = true;
    persistCurrentDraft();
    const state = useStudio.getState();
    const identity = captureProposalIdentity(state, activeDraftKeyRef.current, currentSceneId);
    const snapshot = proposalScene(state, identity);
    const recovery = {
      ...identity,
      revision: proposalRecoveryRevision(identity.projectId, identity.sceneId, snapshot.graph, snapshot.timeline, snapshot.scene),
    };
    setAssistantGenerating(true);
    setMessage(null);
    setProposal(null);
    setPipelineApproval(null);
    setDockTab('AI Search');
    try {
      // One ID for every attempt: a retry after a dropped connection or a server hiccup finds the same run.
      const runId = crypto.randomUUID();
      let run: PipelineRun | undefined;
      for (let attempt = 0; run === undefined; attempt += 1) {
        try {
          run = await api.startPipeline(snapshot, prompt, runId);
        } catch (error) {
          const transient = !(error instanceof ApiError) || [502, 503, 504].includes(error.status ?? 0);
          if (!transient || attempt >= 2) throw error;
          await new Promise((resolve) => window.setTimeout(resolve, 800 * (attempt + 1)));
        }
      }
      if (!mountedRef.current) {
        void api.stopProposal(run.id, 'cancelled').catch(() => undefined);
        return;
      }
      const latestSceneId = sceneIdForDraft(latestDraftProjectRef.current, activeDraftKeyRef.current);
      const latest = captureProposalIdentity(useStudio.getState(), activeDraftKeyRef.current, latestSceneId);
      if (!sameSceneRevision(identity, latest)) {
        setAssistantGenerating(false);
        setMessage({ kind: 'success', text: 'The scene changed. The pending proposal was discarded.' });
        void api.stopProposal(run.id, 'superseded').catch(() => undefined);
        return;
      }
      rememberProposalRun(recovery, run.id);
      setPipelineRun(run);
      setWatchedRun({ id: run.id, identity, recovery, mode: 'pipeline' });
    } catch (error) {
      if (mountedRef.current) {
        setAssistantGenerating(false);
        setMessage({ kind: 'error', text: error instanceof Error ? error.message : 'Could not start the animation pipeline.' });
      }
    } finally {
      startingPipelineRef.current = false;
    }
  }, [
    activeDraftKeyRef,
    assistantGenerating,
    assistantQuery,
    assistantRepairing,
    currentSceneId,
    latestDraftProjectRef,
    persistCurrentDraft,
    proposalDecision,
    setDockTab,
    setMessage,
  ]);

  const cancelPipeline = useCallback(() => {
    stopPendingProposal('cancelled');
    setWatchedRun(null);
    setPipelineRun((current) => current ? { ...current, status: 'cancelled' } : current);
  }, [stopPendingProposal]);

  const generateGraph = useCallback(() => {
    if (assistantQuery.trim()) return requestProposal('generate', assistantQuery, []);
  }, [assistantQuery, requestProposal]);

  const repairGraph = useCallback(() => {
    if (compileIssues.length) {
      return requestProposal(
        'repair',
        assistantQuery.trim() || 'Repair the current graph while preserving its intended animation.',
        compileIssues,
      );
    }
  }, [assistantQuery, compileIssues, requestProposal]);

  const canRepairVisualFinding = useCallback((finding: VisualFinding) => {
    // A repair edits the scene that was rendered, so an export at the other render quality cannot be repaired.
    if (renderStale || !job?.revision || !sameSceneRevision(renderIdentity, currentIdentity) || !finding.boundsPx) return false;
    if (finding.code === 'visual.object_framing') return finding.evidence === 'native_layout';
    if (finding.evidence !== 'native_bounds' && finding.evidence !== 'pixels_and_native_label') return false;
    if (finding.code === 'visual.label_low_contrast' && !finding.backdropColor) return false;
    return nodes.some((node) => (
      node.id === finding.nodeId
      && ['typography.text', 'typography.formula', 'typography.math_terms'].includes(node.data.componentId)
    ));
  }, [currentIdentity, job?.revision, nodes, renderIdentity, renderStale]);

  const repairVisualFinding = useCallback(async (index: number) => {
    if (!job?.revision || renderStale || assistantRepairing || pendingProposal.current || proposalDecision) return;
    const state = useStudio.getState();
    const rendered = captureSceneIdentity(state, activeDraftKeyRef.current, currentSceneId);
    if (!sameSceneRevision(rendered, renderIdentity)) return;
    const snapshot = proposalScene(state, rendered);
    const identity = proposalBaseIdentity(rendered, snapshot.graph);
    setAssistantRepairing(true);
    setMessage(null);
    try {
      const result = await api.proposeVisualRepair(job.id, snapshot, job.revision, index);
      setProposal({ review: result, identity });
      setDockTab('AI Search');
    } catch (error) {
      setMessage({ kind: 'error', text: error instanceof Error ? error.message : 'Could not propose a visual repair.' });
    } finally {
      setAssistantRepairing(false);
    }
  }, [activeDraftKeyRef, assistantRepairing, currentSceneId, job, proposalDecision, renderIdentity, renderStale, setDockTab, setMessage]);

  const applyProposal = useCallback(async (commit = false, candidateJobId?: string) => {
    if (!proposal || proposalDecision || pendingProposal.current || assistantRepairing) return;
    const state = useStudio.getState();
    const identity = captureProposalIdentity(state, activeDraftKeyRef.current, currentSceneId);
    if (!sameSceneRevision(proposal.identity, identity)) return;
    if (commit && (!state.project || state.dirty)) return;
    setProposalDecision('apply');
    try {
      const patch = candidateJobId ? { ...proposal.review.patch, visualCandidateJobId: candidateJobId } : proposal.review.patch;
      const runId = proposal.review.runId;
      const saved = commit && state.project
        ? await api.commitGraphPatch(state.project.id, identity.sceneId, state.project.updatedAt, patch, runId)
        : null;
      const result = saved ?? await api.applyGraphPatch(proposalScene(state, identity), patch, runId);
      if (runId) forgetProposalRun(proposal.identity, runId);
      setProposal(null);
      const current = captureProposalIdentity(useStudio.getState(), activeDraftKeyRef.current, currentSceneId);
      if (!sameSceneRevision(identity, current)) {
        setMessage({
          kind: saved ? 'success' : 'error',
          text: saved
            ? 'The revision was saved. Your newer edits are still in the editor.'
            : 'The scene changed while applying the proposal. Request a new proposal.',
        });
        return;
      }
      useStudio.getState().applyGeneratedGraph(result.graph, result.timeline, result.scene);
      if (saved) markSaved(saved.project);
      setMessage({ kind: 'success', text: saved ? 'Applied and saved the revision.' : 'Applied the proposed edits.' });
      if (pipelineRun && proposal.review.runId === pipelineRun.id) {
        const applied = captureProposalIdentity(useStudio.getState(), activeDraftKeyRef.current, currentSceneId);
        setPipelineApproval({ runId: pipelineRun.id, identity: applied });
        setPipelineRun({ ...pipelineRun, status: saved ? 'committed' : 'applied' });
      } else {
        setDockTab('Timeline');
      }
    } catch (error) {
      setMessage({ kind: 'error', text: error instanceof Error ? error.message : 'Could not apply the proposal.' });
    } finally {
      setProposalDecision(null);
    }
  }, [
    activeDraftKeyRef,
    assistantRepairing,
    currentSceneId,
    markSaved,
    pipelineRun,
    proposal,
    proposalDecision,
    setDockTab,
    setMessage,
  ]);

  const repairProposalCandidate = useCallback(async (index: number) => {
    const runId = proposal?.review.runId;
    if (!proposal || !runId || assistantRepairing || proposalDecision || pendingProposal.current) return;
    const state = useStudio.getState();
    const identity = captureProposalIdentity(state, activeDraftKeyRef.current, currentSceneId);
    if (!sameSceneRevision(proposal.identity, identity)) return;
    setAssistantRepairing(true);
    setMessage(null);
    try {
      const snapshot = proposalScene(state, identity);
      const review = await api.repairProposalCandidate(runId, snapshot, proposal.review.ir_digest, index);
      if (review.runId) rememberProposalRun({
        ...identity, revision: proposalRecoveryRevision(identity.projectId, identity.sceneId, snapshot.graph, snapshot.timeline, snapshot.scene),
      }, review.runId);
      setProposal((current) => current === proposal ? { review, identity } : current);
    } catch (error) {
      setMessage({ kind: 'error', text: error instanceof Error ? error.message : 'Could not repair the candidate.' });
    } finally {
      setAssistantRepairing(false);
    }
  }, [activeDraftKeyRef, assistantRepairing, currentSceneId, proposal, proposalDecision, setMessage]);

  const rejectProposal = useCallback(async () => {
    if (!proposal || proposalDecision) return;
    setProposalDecision('reject');
    try {
      if (proposal.review.runId) {
        await api.rejectProposal(proposal.review.runId);
        forgetProposalRun(proposal.identity, proposal.review.runId);
      }
      setProposal((current) => current === proposal ? null : current);
    } catch (error) {
      setMessage({ kind: 'error', text: error instanceof Error ? error.message : 'Could not reject the proposal.' });
    } finally {
      setProposalDecision(null);
    }
  }, [proposal, proposalDecision, setMessage]);

  return {
    assistantQuery,
    setAssistantQuery,
    assistantResults,
    assistantLoading,
    assistantGenerating,
    assistantRepairing,
    assistantReindexing,
    explainingNodeId,
    nodeExplanation,
    proposal,
    proposalDecision,
    proposalIdentity,
    pipelineRun,
    approvedPipeline,
    canCancelDirectProposal: hasDirectProposalInFlight || Boolean(watchedRun?.mode === 'recovery' && pipelineRun?.id !== watchedRun.id),
    runSearch,
    suggestAnimations,
    explainNode,
    reindexKnowledge,
    stopPendingProposal,
    createAnimation,
    cancelPipeline,
    generateGraph,
    repairGraph,
    canRepairVisualFinding,
    repairVisualFinding,
    applyProposal,
    repairProposalCandidate,
    rejectProposal,
  };
}
