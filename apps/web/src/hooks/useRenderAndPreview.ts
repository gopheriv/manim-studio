import { useCallback, useEffect, useMemo, useRef, useState, type RefObject } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { api, ApiError } from '../api';
import { bypassedNodes } from '../bypass';
import { formatBytes } from '../components/dock/AssetsPanel';
import { inPart, smallerPart } from '../renderPart';
import { recoveries, renderNeeds, resolveBackend, reuseText, slowChoice, type Recovery } from '../renderRecovery';
import { useElapsedSeconds } from '../renderStatus';
import { sceneOutputKey, updateSceneOutputMap, withJob, withoutPart, type SceneOutput } from '../sceneOutputs';
import { compositionRevision, resolveHistoricalSceneIdentity, sameSceneRevision, sceneRevision, type SceneContentGraph, type SceneRevisionIdentity } from '../sceneRevision';
import { toProjectDocument, useStudio } from '../store';
import type {
  AudioClip,
  BackendChoice,
  ComponentDefinition,
  FormulaEngine,
  ProjectDocument,
  ProjectGraph,
  RenderBackend,
  RenderJob,
  SceneConfig,
  SceneDocument,
  TimeRange,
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
  useStudioQueryComponents,
  useStudioQueryHealth,
  useStudioQueryRenderer,
} from '../workspace/queries';
import type { StudioTransport } from '../transport/studioTransport';
import type { BusyAction, DockTab, WorkspaceMessage } from '../workspace/types';

const EMPTY_SCENES: SceneDocument[] = [];
const EMPTY_ISSUES: ValidationIssue[] = [];
const EMPTY_COMPONENTS: ComponentDefinition[] = [];

export type PipelineApproval = { runId: string; identity: SceneRevisionIdentity };

type PreviewFrameSnapshot = {
  blob: Blob;
  url: string;
  time: number;
  durationMs: number;
  identity: SceneRevisionIdentity;
  backend: RenderBackend;
  formulas: FormulaEngine;
};

/** Settings for one attempt that differ from the ones in use, after a failed one. */
type AttemptOptions = { backend?: BackendChoice; formulas?: FormulaEngine };

/** Problems of the renderer or of a run, which the stage explains; the Python tab lists the graph's own. */
const rendererIssues = (error: unknown) => error instanceof ApiError && error.issues.some((issue) => issue.code.startsWith('render.'));

const clearRefusal = (output: SceneOutput): SceneOutput => output.refused ? { ...output, refused: undefined } : output;

/** The blocks at fault keep their badge on the graph; the compiled Python stays as it is. */
const refuse = (output: SceneOutput, identity: SceneRevisionIdentity, issues: ValidationIssue[], still: boolean, quality?: SceneConfig['quality'], range?: TimeRange): SceneOutput =>
  ({ ...output, refused: { identity, issues, still, quality, range } });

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

  const [previewMode, setPreviewMode] = useState<'manim' | 'approximate'>('approximate');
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
  const componentsQuery = useStudioQueryComponents();
  const [backendOverride, setBackendOverride] = useState<BackendChoice | null>(null);
  const [formulasOverride, setFormulasOverride] = useState<FormulaEngine | null>(null);
  const bypassed = useStudio((state) => bypassedNodes(state.nodes, state.edges));
  const needs = useMemo(
    () => renderNeeds(contentGraph.nodes.filter((node) => !bypassed.has(node.id)), componentsQuery.data ?? EMPTY_COMPONENTS),
    [bypassed, componentsQuery.data, contentGraph.nodes],
  );
  const capabilities = rendererQuery.data?.backends;
  const backendChoice: BackendChoice = backendOverride ?? rendererQuery.data?.defaultBackend ?? 'cairo';
  const rendererBackend = resolveBackend(backendChoice, needs, capabilities);
  const formulaChoice: FormulaEngine = formulasOverride ?? rendererQuery.data?.defaultFormulas ?? 'latex';
  const formulas: FormulaEngine = needs.tex ? formulaChoice : 'latex';
  // Sent as chosen, or left to the server while its default is not known here yet.
  const requestedFormulas = formulasOverride ?? rendererQuery.data?.defaultFormulas;
  // A finished video takes over the stage by itself, unless the stage was in use while it rendered.
  const stageTouchedRef = useRef(false);
  const noteStageUse = useCallback(() => { stageTouchedRef.current = true; }, []);
  const [readyJobId, setReadyJobId] = useState<string | null>(null);
  const [dismissedJobId, setDismissedJobId] = useState<string | null>(null);

  // What a rendered MP4 depends on beyond the graph revision: the audio mix and the render backend.
  const compositionIdentity = useMemo<SceneRevisionIdentity>(() => ({
    ...currentIdentity,
    revision: compositionRevision(
      currentIdentity.projectId, currentIdentity.sceneId, contentGraph, timeline, scene, audioTracks, rendererBackend, formulas,
    ),
  }), [audioTracks, contentGraph, currentIdentity, formulas, rendererBackend, scene, timeline]);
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
      formulas,
    ),
  }), [audioTracks, contentGraph, currentIdentity, formulas, rendererBackend, scene, timeline]);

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
    && previewFrame.backend === rendererBackend
    && previewFrame.formulas === formulas,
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

  // Node cards show a badge for problems from the last compile, still or render, until the scene changes.
  const refusedNow = currentOutput?.refused && sameSceneRevision(currentOutput.refused.identity, currentIdentity) ? currentOutput.refused.issues : EMPTY_ISSUES;
  const failedNow = job && !renderActive && !renderStale ? job.diagnostics ?? EMPTY_ISSUES : EMPTY_ISSUES;
  useEffect(() => {
    const byNode: Record<string, string[]> = {};
    for (const issue of [...(compiledStale ? EMPTY_ISSUES : compileIssues), ...refusedNow, ...failedNow]) {
      if (issue.nodeId) (byNode[issue.nodeId] ??= []).push(issue.message);
    }
    setNodeIssues(byNode);
  }, [compileIssues, compiledStale, failedNow, refusedNow, setNodeIssues]);

  const activeRenderEntries = useMemo(
    () => Object.entries(sceneOutputs).filter(([, output]) => output.job?.status === 'queued' || output.job?.status === 'running'),
    [sceneOutputs],
  );
  const renderQueries = useStudioQueriesRenders(activeRenderEntries.map(([, output]) => output.job!.id), job?.id ?? null, applyVisibleLogs);
  const handledTerminalJobsRef = useRef(new Set<string>());

  const showFinishedRender = useCallback((finished: RenderJob, stale: boolean) => {
    // Show the finished video instead of an older still captured at the same playhead.
    setPreviewFrame(null);
    const part = finished.renderRange;
    if (stale || stageTouchedRef.current || transport.getSnapshot().playing) setReadyJobId(finished.id);
    else {
      setPreviewMode('manim');
      if (part && !inPart(transport.getTime(), part)) transport.seek(part.start);
    }
    if (!part) onRenderSucceeded?.(finished);
    setMessage({ kind: 'success', text: ['Render finished. MP4 artifact verified.', reuseText(finished)].filter(Boolean).join(' ') });
  }, [onRenderSucceeded, setMessage, transport]);

  useEffect(() => {
    renderQueries.forEach((query, index) => {
      const data = query.data;
      const entry = activeRenderEntries[index];
      if (!data || !entry) return;
      const [scope, output] = entry;
      const identity = output.renderIdentity;
      if (!identity) return;
      updateSceneOutput(identity, (previous) => {
        // The query cache keeps the same object until something in it changes, progress included.
        return previous.job === data ? previous : { ...previous, job: data };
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
        if (data.status === 'succeeded') showFinishedRender(data, renderStale);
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
    queryClient,
    renderQueries,
    renderStale,
    setBusy,
    setDockTab,
    setMessage,
    showFinishedRender,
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

  const previewFrameAtPlayhead = useCallback(async (time = transport.getTime(), options: AttemptOptions = {}) => {
    const backend = options.backend ?? backendChoice;
    const engine = options.formulas ?? formulas;
    setPreviewMode('manim');
    const requestId = ++previewFrameRequestRef.current;
    const identity = currentIdentity;
    if (transport.getTime() !== time) transport.seek(time);
    const requestedPlayhead = transport.getTime();
    setPreviewFrameRequest({ time, startedAt: Date.now() });
    setPreviewFrameError(null);
    updateSceneOutput(identity, clearRefusal);
    try {
      const scope = currentProject?.id === identity.projectId
        ? { projectId: identity.projectId, sceneId: identity.sceneId }
        : undefined;
      const result = await api.previewFrame(currentGraph, timeline, scene, time, backend, options.formulas ?? requestedFormulas, scope);
      if (requestId !== previewFrameRequestRef.current) return;
      setManimWarm(true);
      if (!sameSceneRevision(identity, getLatestIdentity())) return;
      const url = URL.createObjectURL(result.blob);
      setPreviewFrame({ blob: result.blob, url, time: result.time, durationMs: result.durationMs, identity,
        backend: resolveBackend(backend, needs, capabilities), formulas: engine });
      // Respect a scrub or playback advance made while the still was rendering.
      if (transport.getTime() === requestedPlayhead && requestedPlayhead !== result.time) transport.seek(result.time);
      onPreviewFrameReady?.(result.time);
    } catch (error) {
      if (requestId === previewFrameRequestRef.current && sameSceneRevision(identity, getLatestIdentity())) {
        if (error instanceof ApiError && rendererIssues(error)) {
          updateSceneOutput(identity, (previous) => refuse(previous, identity, error.issues, true));
          return;
        }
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
    backendChoice,
    capabilities,
    currentGraph,
    currentIdentity,
    formulas,
    currentProject?.id,
    getLatestIdentity,
    needs,
    onPreviewFrameReady,
    requestedFormulas,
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
  const render = useCallback(async ({ approval, quality, range, ...options }: {
    approval?: PipelineApproval; quality?: SceneConfig['quality'];
    /** Draw only these seconds of the scene. */
    range?: TimeRange;
  } & AttemptOptions = {}) => {
    const startedAt = Date.now();
    const backend = options.backend ?? backendChoice;
    const engine = options.formulas ?? formulas;
    stageTouchedRef.current = false;
    setReadyJobId(null);
    setBusy('render');
    setMessage(null);
    let requestIdentity: SceneRevisionIdentity | null = null;
    try {
      const state = useStudio.getState();
      const identity = captureSceneIdentity(state, activeDraftKeyRef.current, currentSceneId);
      requestIdentity = identity;
      updateSceneOutput(identity, clearRefusal);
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
          identity.projectId, identity.sceneId, requestGraph, state.timeline, requestScene, state.audioTracks,
          resolveBackend(backend, needs, capabilities), engine,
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
          rendererBackend: backend,
          formulas: options.formulas ?? requestedFormulas,
          renderRange: approval ? undefined : range,
        },
      );
      updateSceneOutput(identity, (previous) => withJob(previous, result, renderIdentity, renderComposition));
      if (result.status === 'succeeded') showFinishedRender(result, false);
      setRenderClock({ jobId: result.id, startedAt });
      // An approved lesson is compiled for a 1080p final export whatever the scene's quality says.
      setExportQualities((current) => ({ ...current, [result.id]: approval ? 'production' : requestScene.quality }));
      // Progress shows in the preview panel; the dock stays where the user left it (a failure opens Logs).
      if (sameSceneRevision(identity, getLatestIdentity())) setJobLogs(result.id, `Render ${result.status}: ${result.message ?? 'queued'}\n`);
    } catch (error) {
      if (requestIdentity && sameSceneRevision(requestIdentity, getLatestIdentity())) {
        if (error instanceof ApiError && rendererIssues(error)) {
          const identity = requestIdentity;
          updateSceneOutput(identity, (previous) => refuse(previous, identity, error.issues, false, quality, range));
          setMessage({ kind: 'error', text: 'This scene cannot be rendered yet. The reasons are under the stage.' });
          return;
        }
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
    backendChoice,
    capabilities,
    currentSceneId,
    formulas,
    getLatestIdentity,
    latestDraftProjectRef,
    needs,
    projectNameRef,
    projectScenes,
    queryClient,
    requestedFormulas,
    setJobLogs,
    setBusy,
    setDockTab,
    setMessage,
    showFinishedRender,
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
    updateSceneOutput(identity, (previous) => withJob(previous, selected, matched));
    if (selected.status === 'succeeded') {
      setPreviewFrame(null);
      setPreviewMode('manim');
    }
    transport.seek(selected.renderRange?.start ?? 0);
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
        updateSceneOutput(currentOutput.renderIdentity, (previous) => previous.job?.id !== target.id ? previous : previous.job.renderRange ? withoutPart(previous) : { ...previous, job: null });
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

  // Why the last attempt at this scene did not work, until it is dismissed, changed or tried again.
  const jobQuality = job ? qualityOf(job.id) : undefined;
  const refused = currentOutput?.refused;
  const renderFailure = useMemo(() => {
    const context = { backend: rendererBackend, threeD: needs.threeD, opengl: Boolean(capabilities?.opengl) && !needs.cairoOnly };
    if (refused && sameSceneRevision(refused.identity, currentIdentity)) {
      const { issues, still, quality, range } = refused;
      return { title: still ? 'This frame could not be rendered' : 'This scene cannot be rendered yet', issues, still, quality, range, hasLog: false,
        actions: recoveries(issues, { ...context, part: still || Boolean(range), production: (quality ?? scene.quality) === 'production' }) };
    }
    if (!job || job.id === dismissedJobId) return null;
    const range = job.renderRange ?? undefined;
    if (job.status === 'succeeded' && job.diagnostics?.length && !renderStale) {
      return { title: 'The MP4 is finished, but not everything can be seen', issues: job.diagnostics, still: false, quality: jobQuality, range, hasLog: true,
        warning: true, actions: [] };
    }
    if (job.status !== 'failed') return null;
    const issues = job.diagnostics?.length ? job.diagnostics : [{ code: 'render.failed', message: job.message ?? 'The render failed.' }];
    return { title: 'Render failed', issues, still: false, quality: jobQuality, range, hasLog: true,
      actions: recoveries(issues, { ...context, part: Boolean(range), backend: job.rendererBackend ?? rendererBackend, production: jobQuality === 'production' }) };
  }, [capabilities?.opengl, currentIdentity, dismissedJobId, job, jobQuality, needs, refused, rendererBackend, renderStale, scene.quality]);

  const dismissRenderFailure = useCallback(() => {
    if (refused) updateSceneOutput(refused.identity, clearRefusal);
    else if (job) setDismissedJobId(job.id);
  }, [job, refused, updateSceneOutput]);

  const recoverRender = useCallback((action: Recovery) => {
    const options: AttemptOptions & { range?: TimeRange } = { range: renderFailure?.range };
    if (action === 'smaller-part') {
      const { timeline: events, chapters } = useStudio.getState();
      options.range = smallerPart(transport.getTime(), transport.getSnapshot().loop, chapters, events);
    }
    if (action === 'builtin-formulas') setFormulasOverride(options.formulas = 'builtin');
    if (action === 'use-cairo') setBackendOverride(options.backend = 'cairo');
    if (action === 'use-opengl') setBackendOverride(options.backend = 'opengl');
    if (renderFailure?.still) void previewFrameAtPlayhead(undefined, options);
    else void render({ quality: action === 'preview-quality' ? 'preview' : renderFailure?.quality, ...options });
  }, [previewFrameAtPlayhead, render, renderFailure, transport]);

  // Said while it renders, because that is when the wait is noticed.
  const slowBackend = renderActive && slowChoice(needs, job?.rendererBackend ?? rendererBackend, jobQuality, capabilities);
  const switchToGraphicsCard = useCallback(async () => {
    const range = job?.renderRange ?? undefined;
    await cancelRender();
    setBackendOverride('opengl');
    await render({ backend: 'opengl', quality: jobQuality, range });
  }, [cancelRender, job?.renderRange, jobQuality, render]);

  const showWholeScene = useCallback(() => {
    if (!currentOutput?.renderIdentity) return;
    updateSceneOutput(currentOutput.renderIdentity, withoutPart);
  }, [currentOutput?.renderIdentity, updateSceneOutput]);

  const changePreviewMode = useCallback((next: 'manim' | 'approximate') => {
    setReadyJobId(null);
    setPreviewMode(next);
    const part = job?.id === readyJobId ? job?.renderRange : null;
    if (next === 'manim' && part && !inPart(transport.getTime(), part)) transport.seek(part.start);
  }, [job?.id, job?.renderRange, readyJobId, transport]);

  return {
    healthQuery,
    rendererQuery,
    rendererBackend,
    backendChoice,
    formulas,
    formulaChoice,
    setRendererBackend: setBackendOverride,
    setFormulas: setFormulasOverride,
    noteStageUse,
    renderReady: job?.status === 'succeeded' && job.id === readyJobId && previewMode === 'approximate',
    dismissRenderReady: () => setReadyJobId(null),
    renderFailure,
    dismissRenderFailure,
    recoverRender,
    slowBackend,
    switchToGraphicsCard,
    showWholeScene,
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
    setPreviewMode: changePreviewMode,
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
