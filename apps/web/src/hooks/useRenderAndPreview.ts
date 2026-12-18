import { useCallback, useEffect, useMemo, useRef, useState, type RefObject } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { api, ApiError } from '../api';
import { formatBytes } from '../components/dock/AssetsPanel';
import { useElapsedSeconds } from '../renderStatus';
import { sceneOutputKey, updateSceneOutputMap, type SceneOutput } from '../sceneOutputs';
import { compositionRevision, resolveHistoricalSceneIdentity, sameSceneRevision, sceneRevision, type SceneContentGraph, type SceneRevisionIdentity } from '../sceneRevision';
import { toProjectDocument, useStudio } from '../store';
import type {
  AudioClip,
  ProjectDocument,
  ProjectGraph,
  RenderBackend,
  RenderJob,
  SceneConfig,
  SceneDocument,
  TwinReport,
  ValidationIssue,
  VisualFinding,
} from '../types';
import { apiGraph, captureProposalIdentity, captureSceneIdentity, sceneIdForDraft } from '../workspace/projectDocuments';
import { exportCompiledPython } from '../workspace/projectTransfer';
import {
  queryKeys,
  useStudioQueriesRenders,
  useStudioQueryAccountStorage,
  useStudioQueryHealth,
  useStudioQueryRenderer,
} from '../workspace/queries';
import type { StudioTransport } from '../transport/studioTransport';
import type { BusyAction, DockTab, WorkspaceMessage } from '../workspace/types';

const EMPTY_SCENES: SceneDocument[] = [];
const EMPTY_ISSUES: ValidationIssue[] = [];

export type PipelineApproval = { runId: string; identity: SceneRevisionIdentity };

type PreviewFrameSnapshot = {
  blob: Blob;
  url: string;
  time: number;
  durationMs: number;
  identity: SceneRevisionIdentity;
  backend: RenderBackend;
};

export function useRenderAndPreview({
  currentGraph,
  contentGraph,
  currentIdentity,
  otherQualityIdentity,
  audioTracks,
  currentSceneId,
  activeDraftKeyRef,
  latestDraftProjectRef,
  projectNameRef,
  transport,
  setBusy,
  setMessage,
  setDockTab,
  onPreviewFrameReady,
  onRenderSucceeded,
}: {
  currentGraph: ProjectGraph;
  contentGraph: SceneContentGraph;
  currentIdentity: SceneRevisionIdentity;
  otherQualityIdentity: SceneRevisionIdentity;
  /** The audio mix muxed into renders; part of the composition identity that decides render staleness. */
  audioTracks: AudioClip[];
  currentSceneId: string;
  activeDraftKeyRef: RefObject<string | null>;
  latestDraftProjectRef: RefObject<ProjectDocument | null>;
  projectNameRef: RefObject<string>;
  transport: StudioTransport;
  setBusy: (next: BusyAction | ((current: BusyAction) => BusyAction)) => void;
  setMessage: (message: WorkspaceMessage | null) => void;
  setDockTab: (tab: DockTab) => void;
  onPreviewFrameReady?: (time: number) => void;
  onRenderSucceeded?: (job: RenderJob) => void;
}) {
  const queryClient = useQueryClient();
  const healthQuery = useStudioQueryHealth();
  const rendererQuery = useStudioQueryRenderer();
  const currentProject = useStudio((state) => state.project);
  const timeline = useStudio((state) => state.timeline);
  const scene = useStudio((state) => state.scene);
  const projectScenes = useStudio((state) => state.project?.scenes ?? EMPTY_SCENES);
  const setNodeIssues = useStudio((state) => state.setNodeIssues);

  const storageQuery = useStudioQueryAccountStorage();

  const [previewMode, setPreviewMode] = useState<'manim' | 'approximate'>('manim');
  const previewVideoRef = useRef<HTMLVideoElement>(null);
  const [previewFrame, setPreviewFrame] = useState<PreviewFrameSnapshot | null>(null);
  // The still being rendered: its playhead time and when the request started, for the elapsed-time readout.
  const [previewFrameRequest, setPreviewFrameRequest] = useState<{ time: number; startedAt: number } | null>(null);
  const previewFrameLoading = previewFrameRequest !== null;
  const previewFrameElapsed = useElapsedSeconds(previewFrameRequest?.startedAt ?? null);
  // The first Manim render after the API starts can take minutes; once one finishes here, later ones skip the note.
  const [manimWarm, setManimWarm] = useState(false);
  const [previewFrameError, setPreviewFrameError] = useState<string | null>(null);
  const previewFrameRequestRef = useRef(0);

  const [sceneOutputs, setSceneOutputs] = useState<Record<string, SceneOutput>>({});
  const [renderClock, setRenderClock] = useState<{ jobId: string; startedAt: number } | null>(null);
  const [exportQualities, setExportQualities] = useState<Record<string, SceneConfig['quality']>>({});
  const [renderLog, setRenderLog] = useState<{ id: string; text: string } | null>(null);
  const setJobLogs = useCallback((id: string, text: string) => setRenderLog({ id, text }), []);
  const [deletingRenderId, setDeletingRenderId] = useState<string | null>(null);
  const [twinCheck, setTwinCheck] = useState<{ identity: SceneRevisionIdentity; report: TwinReport } | null>(null);
  const [twinChecking, setTwinChecking] = useState(false);
  const [backendOverride, setBackendOverride] = useState<RenderBackend | null>(null);
  const rendererBackend: RenderBackend = backendOverride ?? rendererQuery.data?.defaultBackend ?? 'cairo';

  // What a rendered MP4 depends on beyond the graph revision: the audio mix and the render backend.
  const compositionIdentity = useMemo<SceneRevisionIdentity>(() => ({
    ...currentIdentity,
    revision: compositionRevision(
      currentIdentity.projectId, currentIdentity.sceneId, contentGraph, timeline, scene, audioTracks, rendererBackend,
    ),
  }), [audioTracks, contentGraph, currentIdentity, rendererBackend, scene, timeline]);
  const otherQualityCompositionIdentity = useMemo<SceneRevisionIdentity>(() => ({
    ...currentIdentity,
    revision: compositionRevision(
      currentIdentity.projectId,
      currentIdentity.sceneId,
      contentGraph,
      timeline,
      { ...scene, quality: scene.quality === 'production' ? 'preview' : 'production' },
      audioTracks,
      rendererBackend,
    ),
  }), [audioTracks, contentGraph, currentIdentity, rendererBackend, scene, timeline]);

  const currentOutputKey = sceneOutputKey({
    projectId: currentIdentity.projectId,
    sceneId: currentSceneId,
  });
  const currentOutput = sceneOutputs[currentOutputKey];
  const compiledCode = currentOutput?.compiledCode ?? '';
  const compileIssues = currentOutput?.compileIssues ?? EMPTY_ISSUES;
  const job = currentOutput?.job ?? null;
  const visibleJobId = useRef<string | null>(null);
  useEffect(() => { visibleJobId.current = job?.id ?? null; }, [job?.id]);
  const applyVisibleLogs = useCallback((id: string, text: string) => {
    if (id === visibleJobId.current) setJobLogs(id, text);
  }, [setJobLogs]);
  const logs = renderLog && renderLog.id === job?.id ? renderLog.text : 'Render output will appear here.';
  const renderActive = job?.status === 'queued' || job?.status === 'running';
  const renderElapsed = useElapsedSeconds(renderActive && renderClock?.jobId === job?.id ? renderClock.startedAt : null);

  const compiledStale = Boolean(
    currentOutput?.compiledIdentity && !sameSceneRevision(currentOutput.compiledIdentity, currentIdentity),
  );
  // An export at the other render quality still shows the current scene, so only edits make it stale. Renders started
  // here also record their composition, so audio edits and backend switches mark them stale too; jobs picked from
  // history only know their graph revision.
  const renderComposition = currentOutput?.renderComposition;
  const renderStale = Boolean(
    currentOutput?.renderIdentity
    && (renderComposition
      ? !sameSceneRevision(renderComposition, compositionIdentity)
        && !sameSceneRevision(renderComposition, otherQualityCompositionIdentity)
      : !sameSceneRevision(currentOutput.renderIdentity, currentIdentity)
        && !sameSceneRevision(currentOutput.renderIdentity, otherQualityIdentity)),
  );
  const mathFindings = currentOutput?.mathIdentity && sameSceneRevision(currentOutput.mathIdentity, currentIdentity)
    ? currentOutput.mathFindings
    : undefined;
  const previewFrameMatchesScene = Boolean(
    previewFrame
    && sameSceneRevision(previewFrame.identity, currentIdentity)
    && previewFrame.backend === rendererBackend,
  );

  const updateSceneOutput = useCallback((identity: SceneRevisionIdentity, update: (previous: SceneOutput) => SceneOutput) => {
    setSceneOutputs((outputs) => updateSceneOutputMap(outputs, identity, update));
  }, []);

  // Revoke previous preview blob URL when replaced or unmounted.
  useEffect(() => {
    const url = previewFrame?.url;
    return () => {
      if (url) URL.revokeObjectURL(url);
    };
  }, [previewFrame?.url]);

  // Invalidate any in-flight still-frame request on unmount so its blob URL is never created and leaked.
  useEffect(() => () => {
    previewFrameRequestRef.current += 1;
  }, []);

  const getLatestIdentity = useCallback((): SceneRevisionIdentity => {
    const latestSceneId = sceneIdForDraft(latestDraftProjectRef.current, activeDraftKeyRef.current);
    return captureSceneIdentity(useStudio.getState(), activeDraftKeyRef.current, latestSceneId);
  }, [activeDraftKeyRef, latestDraftProjectRef]);

  // Node cards show a badge for problems from the last compile, until the scene changes.
  useEffect(() => {
    const byNode: Record<string, string[]> = {};
    if (!compiledStale) {
      for (const issue of compileIssues) {
        if (issue.nodeId) (byNode[issue.nodeId] ??= []).push(issue.message);
      }
    }
    setNodeIssues(byNode);
  }, [compileIssues, compiledStale, setNodeIssues]);

  const activeRenderEntries = useMemo(
    () => Object.entries(sceneOutputs).filter(([, output]) => output.job?.status === 'queued' || output.job?.status === 'running'),
    [sceneOutputs],
  );
  const renderQueries = useStudioQueriesRenders(activeRenderEntries.map(([, output]) => output.job!.id), job?.id ?? null, applyVisibleLogs);
  const handledTerminalJobsRef = useRef(new Set<string>());

  useEffect(() => {
    renderQueries.forEach((query, index) => {
      const data = query.data;
      const entry = activeRenderEntries[index];
      if (!data || !entry) return;
      const [scope, output] = entry;
      const identity = output.renderIdentity;
      if (!identity) return;
      updateSceneOutput(identity, (previous) => {
        if (
          previous.job?.id === data.id
          && previous.job.status === data.status
          && previous.job.stage === data.stage
          && previous.job.updatedAt === data.updatedAt
        ) {
          return previous;
        }
        return { ...previous, job: data };
      });
      if (!['succeeded', 'failed', 'cancelled'].includes(data.status) || handledTerminalJobsRef.current.has(data.id)) return;
      handledTerminalJobsRef.current.add(data.id);
      void api.logs(data.id).then((result) => {
        applyVisibleLogs(data.id, result.logs);
      }).catch(() => undefined);
      if (identity.projectId === currentProject?.id) {
        void queryClient.invalidateQueries({ queryKey: queryKeys.renderHistory(currentProject?.id) });
      }
      if (data.status === 'succeeded') {
        void queryClient.invalidateQueries({ queryKey: queryKeys.accountStorage });
        setManimWarm(true);
      }
      if (scope === currentOutputKey) {
        setBusy(null);
        // Show the finished video instead of an older still captured at the same playhead.
        if (data.status === 'succeeded') {
          setPreviewFrame(null);
          onRenderSucceeded?.(data);
          setMessage({ kind: 'success', text: 'Render finished. MP4 artifact verified.' });
        }
        // Only a failure opens the raw render console; a finished MP4 speaks for itself in the preview.
        if (data.status === 'failed') {
          setMessage({ kind: 'error', text: data.message ?? 'Render failed.' });
          setDockTab('Logs');
        }
      }
    });
  }, [
    activeRenderEntries,
    applyVisibleLogs,
    currentOutputKey,
    currentProject?.id,
    onRenderSucceeded,
    queryClient,
    renderQueries,
    setBusy,
    setDockTab,
    setMessage,
    updateSceneOutput,
  ]);

  const compile = useCallback(async () => {
    setBusy('compile');
    setMessage(null);
    let requestIdentity: SceneRevisionIdentity | null = null;
    try {
      const state = useStudio.getState();
      const identity = captureSceneIdentity(state, activeDraftKeyRef.current, currentSceneId);
      requestIdentity = identity;
      const result = await api.compile({
        graph: apiGraph(state.nodes, state.edges),
        timeline: state.timeline,
        scene: state.scene,
        projectId: identity.projectId,
        sceneId: identity.sceneId,
      });
      updateSceneOutput(identity, (previous) => ({
        ...previous,
        compileIssues: result.issues,
        compiledCode: result.code ?? '',
        sourceMap: result.sourceMap,
        compiledIdentity: identity,
        mathFindings: result.mathFindings,
        mathIdentity: identity,
      }));
      if (sameSceneRevision(identity, getLatestIdentity())) {
        setDockTab('Code');
        if (!result.valid) setMessage({ kind: 'error', text: result.issues.map((issue) => issue.message).join(' · ') });
        else setMessage({ kind: 'success', text: 'Graph validated and compiled to ManimCE Python.' });
      }
    } catch (error) {
      if (!requestIdentity || sameSceneRevision(requestIdentity, getLatestIdentity())) {
        setMessage({ kind: 'error', text: error instanceof Error ? error.message : 'Could not compile graph.' });
      }
    } finally {
      setBusy(null);
    }
  }, [activeDraftKeyRef, currentSceneId, getLatestIdentity, setBusy, setDockTab, setMessage, updateSceneOutput]);

  const previewFrameAtPlayhead = useCallback(async (time = transport.getTime()) => {
    setPreviewMode('manim');
    const requestId = ++previewFrameRequestRef.current;
    const identity = currentIdentity;
    if (transport.getTime() !== time) transport.seek(time);
    const requestedPlayhead = transport.getTime();
    setPreviewFrameRequest({ time, startedAt: Date.now() });
    setPreviewFrameError(null);
    try {
      const scope = currentProject?.id === identity.projectId
        ? { projectId: identity.projectId, sceneId: identity.sceneId }
        : undefined;
      const result = await api.previewFrame(currentGraph, timeline, scene, time, rendererBackend, scope);
      if (requestId !== previewFrameRequestRef.current) return;
      setManimWarm(true);
      if (!sameSceneRevision(identity, getLatestIdentity())) return;
      const url = URL.createObjectURL(result.blob);
      setPreviewFrame({ blob: result.blob, url, time: result.time, durationMs: result.durationMs, identity, backend: rendererBackend });
      // Respect a scrub or playback advance made while the still was rendering.
      if (transport.getTime() === requestedPlayhead && requestedPlayhead !== result.time) transport.seek(result.time);
      onPreviewFrameReady?.(result.time);
    } catch (error) {
      if (requestId === previewFrameRequestRef.current && sameSceneRevision(identity, getLatestIdentity())) {
        setPreviewFrameError(error instanceof Error ? error.message : 'Could not render a still frame.');
        if (error instanceof ApiError && error.issues.length) {
          updateSceneOutput(identity, (previous) => ({
            ...previous,
            compileIssues: error.issues,
            compiledCode: '',
            sourceMap: [],
            compiledIdentity: identity,
          }));
          setDockTab('Code');
        }
      }
    } finally {
      if (requestId === previewFrameRequestRef.current) setPreviewFrameRequest(null);
    }
  }, [
    currentGraph,
    currentIdentity,
    currentProject?.id,
    getLatestIdentity,
    onPreviewFrameReady,
    rendererBackend,
    scene,
    setDockTab,
    transport,
    timeline,
    updateSceneOutput,
  ]);

  /**
   * Render the current scene to MP4. `quality` exports once at another render quality (a final 1080p MP4) without
   * changing the scene's own setting, which drafts keep using. An approved AI lesson is always exported as approved.
   */
  const render = useCallback(async ({ approval, quality }: { approval?: PipelineApproval; quality?: SceneConfig['quality'] } = {}) => {
    const startedAt = Date.now();
    setBusy('render');
    setMessage(null);
    let requestIdentity: SceneRevisionIdentity | null = null;
    try {
      const state = useStudio.getState();
      const identity = captureSceneIdentity(state, activeDraftKeyRef.current, currentSceneId);
      requestIdentity = identity;
      // Approved graph edits are bound to the exact reviewed graph, including its canvas coordinates.
      if (approval && !sameSceneRevision(approval.identity, captureProposalIdentity(state, activeDraftKeyRef.current, currentSceneId))) {
        setMessage({ kind: 'error', text: 'Review the current scene before exporting the lesson.' });
        return;
      }
      const requestGraph = apiGraph(state.nodes, state.edges);
      const validation = await api.validate(requestGraph, state.timeline);
      updateSceneOutput(identity, (previous) => ({
        ...previous,
        mathFindings: validation.mathFindings,
        mathIdentity: identity,
      }));
      if (!validation.valid) {
        updateSceneOutput(identity, (previous) => ({
          ...previous,
          compileIssues: validation.issues,
          compiledCode: '',
          sourceMap: [],
          compiledIdentity: identity,
        }));
        if (sameSceneRevision(identity, getLatestIdentity())) {
          setDockTab('Code');
          setMessage({ kind: 'error', text: validation.issues.map((issue) => issue.message).join(' · ') });
        }
        return;
      }
      const sceneName = projectScenes.find((item) => item.id === identity.sceneId)?.name
        ?? latestDraftProjectRef.current?.name
        ?? projectNameRef.current;
      if (approval) {
        // Validation is asynchronous; a scene switch or a drag since approval must still cancel this export.
        const latestSceneId = sceneIdForDraft(latestDraftProjectRef.current, activeDraftKeyRef.current);
        const latest = captureProposalIdentity(useStudio.getState(), activeDraftKeyRef.current, latestSceneId);
        if (!sameSceneRevision(approval.identity, latest)) return;
      }
      const requestScene = !approval && quality && quality !== state.scene.quality ? { ...state.scene, quality } : state.scene;
      // The job records the revision of what it rendered, so a one-off export at another quality has its own.
      const renderIdentity = requestScene === state.scene
        ? identity
        : { ...identity, revision: sceneRevision(identity.projectId, identity.sceneId, requestGraph, state.timeline, requestScene) };
      const renderComposition: SceneRevisionIdentity = {
        ...identity,
        revision: compositionRevision(
          identity.projectId, identity.sceneId, requestGraph, state.timeline, requestScene, state.audioTracks, rendererBackend,
        ),
      };
      const result = await api.render(
        approval ? identity.projectId : state.project?.id ?? null,
        requestGraph,
        state.timeline,
        requestScene,
        identity.sceneId,
        renderIdentity.revision,
        sceneName,
        approval?.runId,
        {
          audioTracks: state.audioTracks,
          rendererBackend,
        },
      );
      updateSceneOutput(identity, (previous) => ({ ...previous, job: result, renderIdentity, renderComposition }));
      if (result.status === 'succeeded') onRenderSucceeded?.(result);
      setRenderClock({ jobId: result.id, startedAt });
      // An approved lesson is compiled for a 1080p final export whatever the scene's quality says.
      setExportQualities((current) => ({ ...current, [result.id]: approval ? 'production' : requestScene.quality }));
      // Progress shows in the preview panel; the dock stays where the user left it (a failure opens Logs).
      if (sameSceneRevision(identity, getLatestIdentity())) setJobLogs(result.id, `Render ${result.status}: ${result.message ?? 'queued'}\n`);
    } catch (error) {
      if (requestIdentity && sameSceneRevision(requestIdentity, getLatestIdentity())) {
        setMessage({ kind: 'error', text: error instanceof Error ? error.message : 'Could not start render.' });
        if (error instanceof ApiError && error.status === 429 && /storage is full/i.test(error.message)) {
          setDockTab('History');
          void queryClient.invalidateQueries({ queryKey: queryKeys.accountStorage });
        }
      }
    } finally {
      setBusy((current) => current === 'render' ? null : current);
    }
  }, [
    activeDraftKeyRef,
    currentSceneId,
    getLatestIdentity,
    latestDraftProjectRef,
    onRenderSucceeded,
    projectNameRef,
    projectScenes,
    queryClient,
    rendererBackend,
    setJobLogs,
    setBusy,
    setDockTab,
    setMessage,
    updateSceneOutput,
  ]);

  const cancelRender = useCallback(async () => {
    if (!job || !currentOutput?.renderIdentity) return;
    try {
      const cancelled = await api.cancelRender(job.id);
      updateSceneOutput(currentOutput.renderIdentity, (previous) => ({ ...previous, job: cancelled }));
      if (['succeeded', 'failed', 'cancelled'].includes(cancelled.status)) {
        setMessage({ kind: 'success', text: 'Render cancelled.' });
        void api.logs(cancelled.id).then((result) => applyVisibleLogs(cancelled.id, result.logs)).catch(() => undefined);
      }
    } catch (error) {
      setMessage({ kind: 'error', text: error instanceof Error ? error.message : 'Could not cancel render.' });
    }
  }, [applyVisibleLogs, currentOutput?.renderIdentity, job, setMessage, updateSceneOutput]);

  const selectHistoricalJob = useCallback((selected: RenderJob) => {
    const identity: SceneRevisionIdentity = {
      projectId: selected.projectId ?? currentIdentity.projectId,
      sceneId: selected.sceneId ?? currentSceneId,
      revision: selected.revision ?? '',
    };
    const matched = resolveHistoricalSceneIdentity(identity, currentIdentity, otherQualityIdentity, currentGraph, timeline, scene);
    updateSceneOutput(identity, (previous) => ({ ...previous, job: selected, renderIdentity: matched, renderComposition: undefined }));
    transport.seek(0);
  }, [currentGraph, currentIdentity, currentSceneId, otherQualityIdentity, scene, timeline, transport, updateSceneOutput]);

  const deleteRender = useCallback(async (target: { id: string; label: string; sizeBytes?: number }) => {
    if (!window.confirm(`Delete the render from ${target.label}? Its MP4, manifest and logs are removed. This cannot be undone.`)) {
      return;
    }
    setDeletingRenderId(target.id);
    try {
      await api.deleteRender(target.id);
      const shown = useStudio.getState();
      const identity = captureSceneIdentity(shown, activeDraftKeyRef.current, currentSceneId);
      if (job?.id === target.id && currentOutput?.renderIdentity) {
        updateSceneOutput(currentOutput.renderIdentity, (previous) => previous.job?.id === target.id ? { ...previous, job: null } : previous);
      } else if (job?.id === target.id) {
        updateSceneOutput(identity, (previous) => previous.job?.id === target.id ? { ...previous, job: null } : previous);
      }
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: queryKeys.renderHistory(currentProject?.id) }),
        queryClient.invalidateQueries({ queryKey: queryKeys.accountStorage }),
      ]);
      setMessage({
        kind: 'success',
        text: target.sizeBytes ? `Deleted the render and freed ${formatBytes(target.sizeBytes)}.` : 'Deleted the render.',
      });
    } catch (error) {
      setMessage({ kind: 'error', text: error instanceof Error ? error.message : 'Could not delete the render.' });
    } finally {
      setDeletingRenderId(null);
    }
  }, [
    activeDraftKeyRef,
    currentOutput?.renderIdentity,
    currentProject?.id,
    currentSceneId,
    job?.id,
    queryClient,
    setMessage,
    updateSceneOutput,
  ]);

  const showHistoricalLogs = useCallback((selected: RenderJob) => {
    selectHistoricalJob(selected);
    void api.logs(selected.id).then((result) => {
      if (selected.projectId === currentProject?.id || !selected.projectId) applyVisibleLogs(selected.id, result.logs);
    });
    setDockTab('Logs');
  }, [applyVisibleLogs, currentProject?.id, selectHistoricalJob, setDockTab]);

  const checkLayout = useCallback(async () => {
    const identity = currentIdentity;
    setTwinChecking(true);
    try {
      const report = await api.checkTwin(currentGraph, timeline, scene);
      setTwinCheck({ identity, report });
    } catch (error) {
      setMessage({ kind: 'error', text: error instanceof Error ? error.message : 'Could not check the layout.' });
    } finally {
      setTwinChecking(false);
    }
  }, [currentGraph, currentIdentity, scene, setMessage, timeline]);

  const exportCode = useCallback(() => {
    if (!compiledCode) return;
    const projectDocument = toProjectDocument(useStudio.getState(), projectNameRef.current);
    exportCompiledPython(compiledCode, projectDocument.name);
  }, [compiledCode, projectNameRef]);

  const jumpToVisualFinding = useCallback((
    finding: Pick<VisualFinding, 'time' | 'nodeId' | 'message'> & { code: string },
    focusValidationIssue: (issue: ValidationIssue) => void,
  ) => {
    setPreviewMode('manim');
    setPreviewFrame(null);
    transport.seek(finding.time);
    const video = previewVideoRef.current;
    if (video && Number.isFinite(video.duration)) {
      video.pause();
      video.currentTime = Math.min(finding.time, video.duration);
    }
    if (finding.nodeId && !renderStale) {
      focusValidationIssue({ code: finding.code, message: finding.message, nodeId: finding.nodeId });
    }
  }, [renderStale, transport]);

  const resetPreviewForExample = useCallback(() => {
    setPreviewFrame(null);
    setPreviewFrameError(null);
  }, []);

  const refreshHistoryAndStorage = useCallback(() => {
    void queryClient.invalidateQueries({ queryKey: queryKeys.renderHistory(currentProject?.id) });
    void queryClient.invalidateQueries({ queryKey: queryKeys.accountStorage });
  }, [currentProject?.id, queryClient]);

  const qualityOf = useCallback((jobId: string): SceneConfig['quality'] | undefined => {
    // This tab knows what it asked for; after a reload the stored-render record has the quality the job used.
    const quality = exportQualities[jobId] ?? storageQuery.data?.renders.find((item) => item.id === jobId)?.quality;
    return quality === 'preview' || quality === 'production' ? quality : undefined;
  }, [exportQualities, storageQuery.data?.renders]);

  return {
    healthQuery,
    rendererQuery,
    rendererBackend,
    setRendererBackend: setBackendOverride,
    storageQuery,
    currentOutput,
    compiledCode,
    compileIssues,
    mathFindings,
    job,
    renderActive,
    renderElapsed,
    compiledStale,
    renderStale,
    compositionIdentity,
    previewMode,
    setPreviewMode,
    previewVideoRef,
    previewFrame,
    previewFrameUrl: previewFrame?.url ?? null,
    previewFrameMatchesScene,
    previewFrameRequest,
    previewFrameLoading,
    previewFrameElapsed,
    previewFrameError,
    manimWarm,
    logs,
    deletingRenderId,
    twinCheck,
    setTwinCheck,
    twinChecking,
    qualityOf,
    compile,
    render,
    cancelRender,
    deleteRender,
    selectHistoricalJob,
    showHistoricalLogs,
    previewFrameAtPlayhead,
    checkLayout,
    exportCode,
    jumpToVisualFinding,
    resetPreviewForExample,
    refreshHistoryAndStorage,
  };
}
