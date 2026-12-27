import '@xyflow/react/dist/style.css';
import { Suspense, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, type CSSProperties, type ReactNode } from 'react';
import { flushSync } from 'react-dom';
import { ReactFlowProvider } from '@xyflow/react';
import { AlertCircle, LoaderCircle } from 'lucide-react';
import { lazyPanel } from './lazyPanel';
import { AskDrawer } from './components/ask/AskDrawer';
import { BlockActionsContext } from './blockActions';
import { bypassedNodes } from './bypass';
import { GraphCanvas } from './components/canvas/GraphCanvas';
import { HealthStrip } from './components/canvas/HealthStrip';
import { WorkspaceDock } from './components/dock/WorkspaceDock';
import { ErrorBoundary } from './components/ErrorBoundary';
import { Inspector } from './components/inspector/Inspector';
import { ActivityRail } from './components/layout/ActivityRail';
import type { MenuItem } from './components/layout/MenuBar';
import { PanelResizeHandle } from './components/layout/PanelResizeHandle';
import { StatusBar } from './components/layout/StatusBar';
import { TopBar } from './components/layout/TopBar';
import { BlocksDrawer } from './components/library/BlocksDrawer';
import { SaveTemplateDialog } from './components/library/SaveTemplateDialog';
import { PreviewPanel } from './components/preview/PreviewPanel';
import { StageHint } from './components/preview/StageHint';
import { WelcomeCard } from './components/preview/WelcomeCard';
import { LiveStrip } from './components/stage/LiveStrip';
import { SelectionToolbar } from './components/stage/SelectionToolbar';
import { Transport } from './components/stage/Transport';
import { animationGroupOwners, isTimelineAnimation } from './connectionValidation';
import { useAiOrchestration } from './hooks/useAiOrchestration';
import { useBlockAuthoring } from './hooks/useBlockAuthoring';
import { useDiagnosticNavigation } from './hooks/useDiagnosticNavigation';
import { useLiveSession } from './hooks/useLiveSession';
import { usePanelLayout } from './hooks/usePanelLayout';
import { isLessonExample, useParabolaLesson } from './hooks/useParabolaLesson';
import { useWelcome } from './hooks/useWelcome';
import { useRenderAndPreview } from './hooks/useRenderAndPreview';
import { backendName } from './renderRecovery';
import { MacroInspector } from './components/inspector/MacroInspector';
import { useProblemWalk } from './hooks/useProblemWalk';
import { useSceneHealth } from './hooks/useSceneHealth';
import { sceneStart } from './sceneHealth';
import { useStudioTransport } from './hooks/useStudioTransport';
import { useWorkbench, type LayoutMode } from './hooks/useWorkbench';
import { useWorkspaceLifecycle } from './hooks/useWorkspaceLifecycle';
import { useWorkspaceShortcuts } from './hooks/useWorkspaceShortcuts';
import type { WorkspaceShortcut } from './keyboard';
import { LiveProvider } from './live/LiveContext';
import { useLiveExpressions } from './live/useLiveExpressions';
import { useVoice } from './live/useVoice';
import { exportFormat } from './renderStatus';
import { createSceneContentSelector, sceneRevision, type SceneRevisionIdentity } from './sceneRevision';
import { useStudio } from './store';
import { timingOf } from './timeline';
import { compositionDuration, StudioTransport } from './transport/studioTransport';
import type { ComponentDefinition, SceneDocument, StudioNode, TimeRange, ValidationIssue } from './types';
import { deepEqual } from './utils/deepEqual';
import { apiGraph, IS_MAC } from './workspace/projectDocuments';
import { DOCK_TABS, type BusyAction, type DockTab, type WorkspaceMessage } from './workspace/types';

export {
  bootWorkspaceWithRecovery,
  openProjectWithRecovery,
  restoreWorkspaceDraftWithDeps,
  type BootWorkspaceResult,
  type OpenProjectResult,
  type RestoredDraftResult,
  type WorkspaceLoadDependencies,
  type WorkspaceRecoveryMessage,
} from './workspace/recovery';

const EMPTY_COMPONENTS: ComponentDefinition[] = [];
const EMPTY_SCENES: SceneDocument[] = [];
const COMMAND = IS_MAC ? '⌘' : 'Ctrl+';
const SUCCESS_SHOWN_MS = 8000;
const undo = () => useStudio.getState().undo();
const redo = () => useStudio.getState().redo();
/** The blocks an edit command works on: everything selected in the graph, or the block shown in Properties. */
const pickedIds = () => {
  const state = useStudio.getState();
  const selected = state.nodes.filter((node) => node.selected).map((node) => node.id);
  return selected.length ? selected : state.selectedNodeId ? [state.selectedNodeId] : [];
};
const RendererSettingsDialog = lazyPanel(() => import('./components/renderer/RendererSettingsDialog'));

function StudioWorkspace({ sessionControl }: { sessionControl?: ReactNode }) {
  const flowCanvasRef = useRef<HTMLDivElement | null>(null);
  const librarySearchRef = useRef<HTMLInputElement>(null);

  const nodes = useStudio((state) => state.nodes);
  const edges = useStudio((state) => state.edges);
  const timeline = useStudio((state) => state.timeline);
  const chapters = useStudio((state) => state.chapters);
  const nodeIssues = useStudio((state) => state.nodeIssues);
  const audioTracks = useStudio((state) => state.audioTracks);
  const scene = useStudio((state) => state.scene);
  const currentProject = useStudio((state) => state.project);
  const dirty = useStudio((state) => state.dirty);
  const canUndo = useStudio((state) => state.historyPast.length > 0);
  const canRedo = useStudio((state) => state.historyFuture.length > 0);
  const canPaste = useStudio((state) => Boolean(state.clipboard?.nodes.length));
  const projectScenes = useStudio((state) => state.project?.scenes ?? EMPTY_SCENES);
  const activeSceneId = useStudio((state) => state.project?.activeSceneId ?? '');
  const selectedNodeId = useStudio((state) => state.selectedNodeId);
  const setSelectedNodeId = useStudio((state) => state.setSelectedNodeId);
  const selectedMacro = useStudio((state) => state.chapters.find((chapter) => chapter.id === state.selectedMacroId && chapter.macro));
  const setTimeline = useStudio((state) => state.setTimeline);
  const addAudioClip = useStudio((state) => state.addAudioClip);
  const updateAudioClip = useStudio((state) => state.updateAudioClip);
  const removeAudioClip = useStudio((state) => state.removeAudioClip);
  const setScene = useStudio((state) => state.setScene);
  const updateParameters = useStudio((state) => state.updateParameters);
  const changeBlocks = useStudio((state) => state.changeBlocks);
  const removeNodes = useStudio((state) => state.removeNodes);

  const [clock] = useState(() => new StudioTransport());
  const [dockTab, setDockTab] = useState<DockTab>('Timeline');
  const [message, setMessage] = useState<WorkspaceMessage | null>(null);
  const [busy, setBusy] = useState<BusyAction>(null);
  const [rendererSettingsOpen, setRendererSettingsOpen] = useState(false);

  const { workbench, change } = useWorkbench();
  const { mode, drawer } = workbench;
  const openAsk = useCallback(() => change({ drawer: 'ask' }), [change]);
  const goTo = useCallback((next: LayoutMode) => {
    change({ mode: next, tracks: next !== 'stage' });
    setDockTab('Timeline');
  }, [change]);
  useEffect(() => {
    if (message?.kind !== 'success') return;
    const timer = window.setTimeout(() => setMessage((current) => current === message ? null : current), SUCCESS_SHOWN_MS);
    return () => window.clearTimeout(timer);
  }, [message]);

  const { panelSizes, resizePanelTo } = usePanelLayout();
  const lesson = useParabolaLesson({ currentProjectId: currentProject?.id });

  // Holder so openExample can clear preview state without circular hook dependencies.
  const resetPreviewRef = useRef<() => void>(() => undefined);
  const onResetPreviewForExample = useCallback(() => resetPreviewRef.current(), []);

  const lifecycle = useWorkspaceLifecycle({
    busy,
    setBusy,
    setMessage,
    setDockTab,
    setPlayheadTime: clock.seek,
    onResetPreviewForExample,
    setParabolaLesson: lesson.setParabolaLesson,
  });
  const lessonExample = lifecycle.examplesQuery.data?.find(isLessonExample);
  const welcome = useWelcome({
    ready: lifecycle.booted,
    started: canUndo || Boolean(currentProject) || Boolean(lifecycle.projectsQuery.data?.length),
  });

  const currentGraph = useMemo(() => apiGraph(nodes, edges), [nodes, edges]);
  const [selectSceneContent] = useState(createSceneContentSelector);
  const contentGraph = useMemo(() => selectSceneContent(currentGraph), [currentGraph, selectSceneContent]);
  const currentIdentity = useMemo<SceneRevisionIdentity>(() => {
    const projectId = currentProject?.id ?? lifecycle.activeDraftKey ?? 'unsaved';
    return {
      projectId,
      sceneId: lifecycle.currentSceneId,
      revision: sceneRevision(projectId, lifecycle.currentSceneId, contentGraph, timeline, scene),
    };
  }, [currentProject?.id, lifecycle.activeDraftKey, lifecycle.currentSceneId, contentGraph, timeline, scene]);

  // The same scene exported at the other render quality, as a one-off 1080p export is.
  const otherQualityIdentity = useMemo<SceneRevisionIdentity>(() => ({
    ...currentIdentity,
    revision: sceneRevision(
      currentIdentity.projectId,
      currentIdentity.sceneId,
      contentGraph,
      timeline,
      { ...scene, quality: scene.quality === 'production' ? 'preview' : 'production' },
    ),
  }), [currentIdentity, contentGraph, timeline, scene]);

  const rendering = useRenderAndPreview({
    currentGraph,
    contentGraph,
    currentIdentity,
    otherQualityIdentity,
    audioTracks,
    currentSceneId: lifecycle.currentSceneId,
    activeDraftKeyRef: lifecycle.activeDraftKeyRef,
    latestDraftProjectRef: lifecycle.latestDraftProjectRef,
    projectNameRef: lifecycle.projectNameRef,
    transport: clock,
    setBusy,
    setMessage,
    setDockTab,
    onPreviewFrameReady: lesson.notifyPreviewFrame,
    onRenderSucceeded: lesson.notifyRenderJob,
  });

  useLayoutEffect(() => {
    resetPreviewRef.current = rendering.resetPreviewForExample;
  }, [rendering.resetPreviewForExample]);

  const { render: startRender } = rendering;
  const renderPart = useCallback((range: TimeRange) => void startRender({ range }), [startRender]);

  const diagnostics = useDiagnosticNavigation({
    currentIdentity,
    flowCanvasRef,
    setPlayheadTime: clock.seek,
    setDockTab,
  });

  const ai = useAiOrchestration({
    booted: lifecycle.booted,
    currentGraph,
    currentIdentity,
    currentSceneId: lifecycle.currentSceneId,
    activeDraftKeyRef: lifecycle.activeDraftKeyRef,
    latestDraftProjectRef: lifecycle.latestDraftProjectRef,
    compileIssues: rendering.compileIssues,
    job: rendering.job,
    renderIdentity: rendering.currentOutput?.renderIdentity,
    renderStale: rendering.renderStale,
    persistCurrentDraft: lifecycle.persistCurrentDraft,
    setMessage,
    setDockTab,
    openAsk,
  });

  const timelineEnd = useMemo(
    () => timeline.reduce((max, event) => Math.max(max, event.start + event.duration), 0),
    [timeline],
  );
  const sceneDuration = useMemo(() => compositionDuration(timelineEnd, audioTracks), [audioTracks, timelineEnd]);
  const transportDuration = Math.max(4, sceneDuration);
  const transport = useStudioTransport({
    projectId: currentProject?.id ?? null,
    sceneId: lifecycle.currentSceneId,
    duration: transportDuration,
    sceneEnd: sceneDuration,
    frameRate: scene.frameRate,
    audioTracks,
    transport: clock,
  });

  // The scene as it is at the time cursor, with any value that is held or being dragged.
  const { projectId, sceneId } = currentIdentity;
  const voice = useVoice(currentProject?.id ?? null, audioTracks);
  const { live, stageGraph, variant } = useLiveSession({
    nodes, edges, timeline, duration: sceneDuration, clock, sceneKey: `${projectId}/${sceneId}`, graph: currentGraph, onCommit: updateParameters,
  });
  const watched = useLiveExpressions(projectId, sceneId, live.scene);
  const [selectStageContent] = useState(createSceneContentSelector);
  const stageContent = useMemo(
    () => variant ? sceneRevision(projectId, sceneId, selectStageContent(stageGraph), timeline, scene) : currentIdentity.revision,
    [currentIdentity.revision, projectId, scene, sceneId, selectStageContent, stageGraph, timeline, variant],
  );

  const selectFromStage = useCallback((nodeId: string | null, add = false) => {
    const state = useStudio.getState();
    // With Shift the block joins the others, or leaves them.
    const wanted = (node: StudioNode) => (add ? Boolean(node.selected) !== (node.id === nodeId) : node.id === nodeId);
    if (state.nodes.some((node) => Boolean(node.selected) !== wanted(node))) {
      state.setNodes(state.nodes.map((node) => (Boolean(node.selected) === wanted(node) ? node : { ...node, selected: wanted(node) })));
    }
    const left = add ? useStudio.getState().nodes.filter((node) => node.selected) : [];
    state.setSelectedNodeId(add ? (left.find((node) => node.id === nodeId) ?? left[0])?.id ?? null : nodeId);
    if (nodeId) state.revealBlock(nodeId);
  }, []);

  const { clearSelection, focusValidationIssue } = diagnostics;
  const focusIssue = useCallback((issue: ValidationIssue) => {
    if (mode === 'stage') change({ mode: 'split' });
    focusValidationIssue(issue);
  }, [change, focusValidationIssue, mode]);

  const deleteBlocks = useCallback((ids: string[], wires: string[] = []) => {
    const gone = useStudio.getState().nodes.filter((node) => ids.includes(node.id));
    if (gone.length || wires.length) removeNodes(ids, wires);
    if (!gone.length) return;
    setMessage({ kind: 'success', text: gone.length === 1 ? `Deleted ${gone[0].data.name}` : `Deleted ${gone.length} blocks`, action: { label: 'Undo', run: undo } });
  }, [removeNodes]);

  const openSearch = useCallback(() => {
    flushSync(() => change({ drawer: 'blocks' }));
    librarySearchRef.current?.focus();
  }, [change]);

  const renderTarget = rendering.rendererQuery.data;
  const tex = renderTarget?.backends?.tex ?? renderTarget?.latex ?? null;
  const blockCatalog = lifecycle.componentsQuery.data ?? EMPTY_COMPONENTS;
  const isPlaying = useCallback(() => clock.getSnapshot().playing, [clock]);
  const authoring = useBlockAuthoring({
    components: blockCatalog,
    flowCanvasRef,
    getTime: clock.getTime,
    seek: clock.seek,
    isPlaying,
    texMissing: tex === false && rendering.formulaChoice === 'latex',
    pickedIds,
    setMessage,
    focusIssue,
    deleteBlocks,
    saveMacro: (chapterId) => void lifecycle.saveMacro(chapterId),
    setFormulas: rendering.setFormulas,
    setBackend: rendering.setRendererBackend,
  });
  const health = useSceneHealth({
    revision: currentIdentity.revision, graph: currentGraph, nodes, edges, timeline, chapters, components: blockCatalog, enabled: lifecycle.booted,
    renderer: { backend: rendering.rendererBackend, opengl: Boolean(renderTarget?.backends?.opengl), tex, formulas: rendering.formulaChoice },
  });
  const walk = useProblemWalk(health, focusIssue);
  const nextProblem = walk.step;
  const { openQuickAdd, setBypass, tidy } = authoring;
  const nextStep = useMemo(() => sceneStart(nodes, edges, timeline, health), [edges, health, nodes, timeline]);

  const { isHeld, release } = live;
  const onWorkspaceKey = useCallback((action: WorkspaceShortcut) => {
    if (action === 'search') openSearch();
    else if (action === 'delete') {
      const ids = pickedIds();
      if (!ids.length) return false;
      deleteBlocks(ids);
    } else if (action === 'escape') {
      if (!isHeld) return false;
      release();
    } else if (action === 'quick-add') openQuickAdd();
    else if (action === 'tidy') tidy();
    else if (action === 'next-problem' || action === 'previous-problem') {
      if (!health.length) return false;
      nextProblem(action === 'next-problem' ? 1 : -1);
    }
    else if (action === 'mute' || action === 'solo') {
      const ids = pickedIds();
      if (!ids.length) return false;
      setBypass(ids, action);
    } else goTo(action);
    return true;
  }, [deleteBlocks, goTo, health.length, isHeld, nextProblem, openQuickAdd, openSearch, release, setBypass, tidy]);

  useWorkspaceShortcuts({
    openingExample: lifecycle.openingExample,
    onSave: lifecycle.save,
    onCompile: rendering.compile,
    onWorkspace: onWorkspaceKey,
    transport,
    sceneEnd: sceneDuration,
  });

  const addTimelineEvent = useCallback((nodeId: string) => {
    const end = timeline.reduce((value, event) => Math.max(value, event.start + event.duration), 0);
    setTimeline([...timeline, { id: crypto.randomUUID(), nodeId, start: end, duration: 1, easing: 'linear' }]);
  }, [setTimeline, timeline]);

  const tellSnapped = useCallback((text: string) => setMessage({ kind: 'success', text, action: { label: 'Undo', run: undo } }), []);

  const deleteTimelineEvent = useCallback(
    (eventId: string) => setTimeline(timeline.filter((event) => event.id !== eventId)),
    [setTimeline, timeline],
  );

  // Check failures first: the workspace never boots without components and projects.
  if (lifecycle.bootError || (!lifecycle.booted && (lifecycle.componentsQuery.isError || lifecycle.projectsQuery.isError))) {
    return (
      <div className="loading-screen error-screen" role="alert">
        <div className="error-screen-message">
          <AlertCircle /> {lifecycle.bootError ? `Could not open your saved project: ${lifecycle.bootError}` : 'API connection failed. Start the FastAPI service, then retry.'}
        </div>
        <div className="error-screen-actions">
          <button
            type="button"
            className="btn"
            onClick={() => {
              lifecycle.retryBoot();
              void lifecycle.componentsQuery.refetch();
              void lifecycle.projectsQuery.refetch();
            }}
          >
            Retry
          </button>
          {sessionControl}
        </div>
      </div>
    );
  }
  if (lifecycle.componentsQuery.isLoading || lifecycle.projectsQuery.isLoading || !lifecycle.booted) {
    return (
      <div className="loading-screen">
        <LoaderCircle className="spin" size={16} aria-hidden="true" /> Opening Manim Studio
      </div>
    );
  }

  const selectedNode = nodes.find((node) => node.id === selectedNodeId) ?? null;
  const saveLabel = !currentProject ? 'Not saved' : dirty ? 'Unsaved' : 'Saved';
  const projectsWithDrafts = new Set(
    lifecycle.recoverableDrafts
      .filter((item) => item.projectId && item.dirty && item.key !== lifecycle.activeDraftKey)
      .map((item) => item.projectId),
  );
  const savedProjectIds = new Set((lifecycle.projectsQuery.data ?? []).map((item) => item.id));
  const recoverableStandaloneDrafts = lifecycle.recoverableDrafts.filter(
    (item) => item.key !== lifecycle.activeDraftKey && !(item.projectId && savedProjectIds.has(item.projectId)),
  );

  // What Render exports now, and the one-off final export offered while the scene stays at the 480p draft preset.
  const sceneExport = exportFormat(scene);
  const finalExport = exportFormat({ ...scene, quality: 'production' });
  const canExportFinal = scene.quality === 'preview' && !(scene.pixelWidth && scene.pixelHeight);

  // With a private renderer, rendering and still frames wait for it; editing, saving and Fast geometry never do.
  const renderer = rendering.rendererQuery.data;
  const remoteRenderer = renderer?.mode === 'remote' ? renderer : null;
  const renderUnavailable = remoteRenderer && !remoteRenderer.available
    ? remoteRenderer.detail ?? 'Your renderer is unavailable.'
    : null;
  const renderBlocked = busy === 'render' || rendering.renderActive || renderUnavailable !== null;
  const jobQuality = rendering.job ? rendering.qualityOf(rendering.job.id) : undefined;
  const jobExport = jobQuality ? exportFormat({ ...scene, quality: jobQuality }) : null;

  const activeExplanation = selectedNode
    && ai.nodeExplanation?.nodeId === selectedNode.id
    && deepEqual(ai.nodeExplanation.parameters, selectedNode.data.parameters)
    ? ai.nodeExplanation.value
    : null;

  // Blocks that cannot work yet: a problem from the last compile, or a required input without a wire.
  const connected = new Set(edges.map((edge) => `${edge.target}/${edge.targetHandle ?? 'object'}`));
  const leftOut = bypassedNodes(nodes, edges);
  const problems = nodes.filter((node) => !leftOut.has(node.id) && (nodeIssues[node.id]?.length || node.data.inputs.some((port) => port.required && !connected.has(`${node.id}/${port.id}`))));
  const blocking = health.filter((item) => item.level === 'bad').length;

  const owners = animationGroupOwners(nodes, edges);
  const rowCount = nodes.filter((node) => isTimelineAnimation(node.data) && !owners.has(node.id)).length + audioTracks.length;
  const timelineIssue = diagnostics.focusedIssue?.code.startsWith('timeline.') ? 26 : 0;
  const dockHeight = dockTab !== 'Timeline' ? 300 : (workbench.tracks ? 130 + Math.max(1, rowCount) * 26 : 120) + timelineIssue;
  const reviewing = Boolean(ai.proposal || ai.pipelineRun);
  const drawerWidth = drawer === 'blocks' ? panelSizes.library : drawer === 'ask' ? (reviewing ? 420 : 300) : 0;

  const picked = nodes.some((node) => node.selected) || selectedNode !== null;
  const severalObjects = nodes.filter((node) => node.selected && node.data.executionBehavior === 'object').length > 1;
  const editItems: MenuItem[] = [
    { label: 'Undo', keys: `${COMMAND}Z`, run: undo, disabled: !canUndo },
    { label: 'Redo', keys: `${COMMAND}Y`, run: redo, disabled: !canRedo },
    { rule: true },
    { label: 'Copy blocks', keys: `${COMMAND}C`, run: () => useStudio.getState().copyNodes(pickedIds()), disabled: !picked },
    { label: 'Paste blocks', keys: `${COMMAND}V`, run: () => useStudio.getState().pasteNodes(), disabled: !canPaste },
    { label: 'Duplicate blocks', keys: `${COMMAND}D`, run: () => useStudio.getState().duplicateNodes(pickedIds()), disabled: !picked },
    { label: 'Delete blocks', keys: 'Del', run: () => deleteBlocks(pickedIds()), disabled: !picked },
    { label: 'Select all blocks', keys: `${COMMAND}A`, run: () => useStudio.getState().selectAll(), disabled: !nodes.length },
    { label: 'Clear selection', run: clearSelection, disabled: !picked },
    { rule: true },
    { label: 'Add a block', keys: 'Shift+A', run: openQuickAdd },
    { label: 'Mute blocks', keys: 'Shift+M', run: () => setBypass(pickedIds(), 'mute'), disabled: !picked },
    { label: 'Solo blocks', keys: 'Shift+S', run: () => setBypass(pickedIds(), 'solo'), disabled: !picked },
    { label: 'Tidy graph', keys: 'Shift+T', run: tidy, disabled: nodes.length < 2 },
    { label: 'Next problem', keys: 'N', run: () => nextProblem(1), disabled: !health.length },
    { rule: true },
    { label: 'Save graph for reuse', run: () => lifecycle.setSaveTemplateOpen(true), disabled: !nodes.length },
  ];
  const viewItems: MenuItem[] = [
    ...(['stage', 'split', 'graph'] as const).map((id, index): MenuItem => ({ label: `${id[0].toUpperCase()}${id.slice(1)}`, keys: String(index + 1), checked: mode === id, run: () => goTo(id) })),
    { rule: true },
    { label: 'Blocks', keys: '/', checked: drawer === 'blocks', run: () => drawer === 'blocks' ? change({ drawer: null }) : openSearch() },
    { label: 'Ask', checked: drawer === 'ask', run: () => change({ drawer: drawer === 'ask' ? null : 'ask' }) },
    { rule: true },
    ...DOCK_TABS.map((tab): MenuItem => ({ label: tab === 'Code' ? 'Python' : tab === 'Logs' ? 'Log' : tab, checked: dockTab === tab, run: () => setDockTab(tab) })),
    { rule: true },
    { label: 'Graph minimap', checked: workbench.minimap, run: () => change({ minimap: !workbench.minimap }) },
    { label: 'Light theme', checked: workbench.theme === 'light', run: () => change({ theme: workbench.theme === 'light' ? 'dark' : 'light' }) },
  ];

  return (
    <LiveProvider value={live}>
    <BlockActionsContext.Provider value={authoring.actions}>
    <div className={`app m-${mode}${transport.state.playing ? ' playing' : ''}`}>
      <TopBar
        projectName={lifecycle.projectName}
        onProjectNameChange={(name) => {
          lifecycle.setProjectName(name);
          useStudio.setState({ dirty: true });
        }}
        currentProject={currentProject}
        projectScenes={projectScenes}
        activeSceneId={activeSceneId}
        saveLabel={saveLabel}
        busy={busy}
        openingExample={lifecycle.openingExample}
        renderActive={rendering.renderActive}
        renderJob={rendering.job}
        renderUnavailable={renderUnavailable}
        sceneExport={sceneExport}
        quality={scene.quality}
        qualityDetails={{ preview: exportFormat({ ...scene, quality: 'preview' }), production: finalExport }}
        examples={lifecycle.examplesQuery.data ?? []}
        projects={lifecycle.projectsQuery.data ?? []}
        projectsWithDrafts={projectsWithDrafts}
        recoverableStandaloneDrafts={recoverableStandaloneDrafts}
        sessionControl={sessionControl}
        mode={mode}
        canUndo={canUndo}
        canRedo={canRedo}
        editItems={editItems}
        viewItems={viewItems}
        onModeChange={goTo}
        onUndo={undo}
        onRedo={redo}
        onSwitchScene={lifecycle.switchScene}
        onRenameScene={() => void lifecycle.renameScene()}
        onDeleteScene={() => void lifecycle.deleteScene()}
        onDeleteProject={() => void lifecycle.deleteCurrentProject()}
        onNewProject={lifecycle.newProject}
        onCreateScene={() => void lifecycle.createScene()}
        onOpenExample={(id) => void lifecycle.openExample(id)}
        onOpenProject={lifecycle.openProject}
        onExportProject={() => void lifecycle.exportProject()}
        onImportProject={(event) => void lifecycle.importProject(event)}
        onSave={() => void lifecycle.save()}
        onCompile={() => void rendering.compile()}
        onExportCode={rendering.compiledCode ? rendering.exportCode : undefined}
        onRender={() => void rendering.render()}
        onCancelRender={() => void rendering.cancelRender()}
        onQualityChange={(quality) => setScene({ ...scene, quality })}
        onOpenRendererSettings={() => setRendererSettingsOpen(true)}
      />

      <main className="desk" inert={lifecycle.openingExample} aria-busy={lifecycle.openingExample}
        style={{ '--drawer': `${drawerWidth}px`, '--props': `${panelSizes.inspector}px` } as CSSProperties}>
        <ActivityRail drawer={drawer} onChange={(next) => change({ drawer: next })} />

        <section className={`panel drawer${drawer ? ' is-open' : ''}`} aria-label={drawer === 'ask' ? 'Ask' : 'Blocks'} inert={!drawer}>
          <ErrorBoundary key={drawer} inline fallbackTitle="Side panel error">
            {drawer === 'blocks' && <BlocksDrawer
              components={lifecycle.componentsQuery.data ?? EMPTY_COMPONENTS}
              savedComponents={lifecycle.savedComponentsQuery.data ?? []}
              savedComponentsLoading={lifecycle.savedComponentsQuery.isLoading}
              savedComponentsError={lifecycle.savedComponentsQuery.isError}
              hasNodes={nodes.length > 0}
              texMissing={authoring.actions.texMissing}
              searchInputRef={librarySearchRef}
              onOpenSaveTemplate={() => lifecycle.setSaveTemplateOpen(true)}
              onAddComponent={authoring.addById}
              onOpenAudio={() => setDockTab('Audio')}
              onInsertTemplate={(item) => void lifecycle.insertTemplate(item)}
              onRemoveTemplate={(item) => void lifecycle.removeTemplate(item)}
            />}
            {drawer === 'ask' && <AskDrawer
              ai={ai}
              currentGraph={currentGraph}
              timeline={timeline}
              components={lifecycle.componentsQuery.data ?? EMPTY_COMPONENTS}
              canCommit={currentProject !== null && !dirty}
              canRenderFinal={busy !== 'render' && !rendering.renderActive}
              health={rendering.healthQuery.data}
              onFocusIssue={focusIssue}
              onRenderApprovedFinal={() => { if (ai.approvedPipeline) void rendering.render({ approval: ai.approvedPipeline }); }}
              onAddComponent={authoring.addById}
            />}
          </ErrorBoundary>
        </section>

        <div className="centre" style={{ '--dock': `${dockHeight}px` } as CSSProperties}>
          <div className="upper">
            <PreviewPanel
              previewMode={rendering.previewMode}
              onPreviewModeChange={rendering.setPreviewMode}
              scene={scene}
              stageGraph={stageGraph}
              stageVariant={variant}
              stageContent={stageContent}
              toolbar={selectedNode && !(severalObjects && rendering.previewMode === 'approximate') && <SelectionToolbar
                key={selectedNode.id}
                node={selectedNode}
                start={timingOf(selectedNode.id, edges, timeline)?.start ?? null}
                showGraph={mode === 'stage'}
                onColor={(color) => updateParameters(selectedNode.id, { color })}
                onSeek={transport.seek}
                onShowInGraph={() => goTo('split')}
                onDelete={() => deleteBlocks([selectedNode.id])}
              />}
              timeline={timeline}
              nodes={nodes}
              selectedNodeId={selectedNodeId}
              currentIdentity={currentIdentity}
              transport={clock}
              playing={transport.state.playing}
              onStageSelect={selectFromStage}
              onCommitChanges={changeBlocks}
              previewVideoRef={rendering.previewVideoRef}
              previewFrame={rendering.previewFrame}
              previewFrameUrl={rendering.previewFrameUrl}
              previewFrameMatchesScene={rendering.previewFrameMatchesScene}
              previewFrameRequest={rendering.previewFrameRequest}
              previewFrameLoading={rendering.previewFrameLoading}
              previewFrameElapsed={rendering.previewFrameElapsed}
              previewFrameError={rendering.previewFrameError}
              manimWarm={rendering.manimWarm}
              job={rendering.job}
              jobQuality={jobQuality}
              jobExport={jobExport}
              renderActive={rendering.renderActive}
              renderElapsed={rendering.renderElapsed}
              renderStale={rendering.renderStale}
              renderSlowBackend={rendering.slowBackend}
              renderUnavailable={renderUnavailable}
              renderBlocked={renderBlocked}
              rendererBackend={rendering.rendererBackend}
              formulas={rendering.formulas}
              renderReady={rendering.renderReady}
              renderFailure={rendering.renderFailure}
              onCancelRender={() => void rendering.cancelRender()}
              onUseGraphicsCard={() => void rendering.switchToGraphicsCard()}
              onShowWholeScene={rendering.showWholeScene}
              onRecoverRender={rendering.recoverRender}
              onDismissRenderReady={rendering.dismissRenderReady}
              onDismissRenderFailure={rendering.dismissRenderFailure}
              onStageUse={rendering.noteStageUse}
              remoteRenderer={remoteRenderer}
              busy={busy}
              sceneExport={sceneExport}
              finalExport={finalExport}
              canExportFinal={canExportFinal}
              twinCheck={rendering.twinCheck}
              twinChecking={rendering.twinChecking}
              assistantRepairing={ai.assistantRepairing}
              activeParabolaLesson={lesson.activeParabolaLesson}
              hint={welcome.show && lessonExample && nodes.length > 0
                ? <WelcomeCard opening={lifecycle.openingExample} onStartLesson={() => void lifecycle.openExample(lessonExample.id)} onHide={welcome.hide} />
                : nextStep && <StageHint start={nextStep} onAddBlock={openSearch} onStep={authoring.start} />}
              onPreviewFrame={(time) => void rendering.previewFrameAtPlayhead(time)}
              onCheckLayout={() => void rendering.checkLayout()}
              onDismissTwinCheck={() => rendering.setTwinCheck(null)}
              onOpenLogs={() => setDockTab('Logs')}
              onFocusIssue={focusIssue}
              onJumpToVisualFinding={(finding) => rendering.jumpToVisualFinding(finding, focusIssue)}
              canRepairVisualFinding={ai.canRepairVisualFinding}
              onRepairVisualFinding={(index) => void ai.repairVisualFinding(index)}
              onRender={() => void rendering.render()}
              onRenderFinal={() => void rendering.render({ quality: 'production' })}
              onOpenRendererSettings={() => setRendererSettingsOpen(true)}
            >
              <Transport transport={transport} words={voice.words} />
              <LiveStrip expressions={watched.expressions} full={watched.full} onChange={watched.change} onSelect={selectFromStage} />
            </PreviewPanel>

            <section className="graphcol" aria-label="Graph" inert={mode === 'stage'}>
              <ErrorBoundary inline fallbackTitle="Graph error">
                <GraphCanvas
                  components={lifecycle.componentsQuery.data ?? EMPTY_COMPONENTS}
                  showMinimap={workbench.minimap && mode !== 'stage'}
                  onSelect={setSelectedNodeId}
                  onRemove={deleteBlocks}
                  onRenderPart={renderBlocked ? null : renderPart}
                  onTidy={tidy}
                  canvasRef={flowCanvasRef}
                />
              </ErrorBoundary>
            </section>
          </div>
          <div className="health-row">
            <HealthStrip items={health} walk={walk} onSelect={(nodeId) => focusIssue({ code: 'scene.check', message: '', nodeId })} onFix={authoring.fix} />
          </div>

          <WorkspaceDock
            dockTab={dockTab}
            onDockTabChange={setDockTab}
            openingExample={lifecycle.openingExample}
            nodes={nodes}
            edges={edges}
            timeline={timeline}
            chapters={chapters}
            audioTracks={audioTracks}
            voice={voice}
            tracks={workbench.tracks}
            magnet={workbench.magnet}
            onTracksChange={(tracks) => change({ tracks })}
            onMagnetChange={(magnet) => change({ magnet })}
            onSnapped={tellSnapped}
            projectName={lifecycle.projectName}
            selectedNodeId={selectedNodeId}
            transport={transport}
            onTimelineChange={setTimeline}
            onAddAudioClip={addAudioClip}
            onUpdateAudioClip={updateAudioClip}
            onRemoveAudioClip={removeAudioClip}
            onAssetCreated={lifecycle.registerProjectAsset}
            onMessage={setMessage}
            onSelectNode={selectFromStage}
            onDeleteTimelineEvent={deleteTimelineEvent}
            focusedIssue={diagnostics.focusedIssue}
            currentProject={currentProject}
            currentSceneId={lifecycle.currentSceneId}
            health={rendering.healthQuery.data}
            compiledCode={rendering.compiledCode}
            compiledStale={rendering.compiledStale}
            compileIssues={rendering.compileIssues}
            sourceMap={rendering.currentOutput?.sourceMap}
            mathFindings={rendering.mathFindings}
            renderStale={rendering.renderStale}
            renderBlocked={renderBlocked}
            onRenderPart={renderPart}
            job={rendering.job}
            logs={rendering.logs}
            storage={rendering.storageQuery.data}
            storageLoading={rendering.storageQuery.isLoading}
            storageError={rendering.storageQuery.isError}
            deletingRenderId={rendering.deletingRenderId}
            assets={lifecycle.assets}
            assetUploading={lifecycle.assetUploading}
            assistantRepairing={ai.assistantRepairing}
            onRefreshHistory={rendering.refreshHistoryAndStorage}
            onSelectHistoricalJob={rendering.selectHistoricalJob}
            onShowHistoricalLogs={rendering.showHistoricalLogs}
            onDeleteRender={(target) => void rendering.deleteRender(target)}
            onUploadAsset={(file) => void lifecycle.uploadAsset(file)}
            onDeleteAsset={(assetId) => void lifecycle.deleteAsset(assetId)}
            onCompile={() => void rendering.compile()}
            onExportCode={rendering.exportCode}
            onRepairGraph={() => void ai.repairGraph()}
            onFocusIssue={focusIssue}
            onFocusMathField={diagnostics.focusMathField}
            onCancelRender={() => void rendering.cancelRender()}
          />
        </div>

        <aside className="panel properties-panel" aria-label="Properties">
          <ErrorBoundary inline fallbackTitle="Properties error">
            {selectedNode ? (
              <Inspector
                node={selectedNode}
                issue={diagnostics.focusedIssue?.nodeId === selectedNode.id ? diagnostics.focusedIssue : undefined}
                words={voice.words}
                texMissing={authoring.actions.texMissing}
                onSelect={selectFromStage}
                onPreviewFrame={() => void rendering.previewFrameAtPlayhead(clock.getTime())}
                onAddTimeline={() => addTimelineEvent(selectedNode.id)}
                canExplain={Boolean(rendering.healthQuery.data?.llmConfigured)}
                explaining={ai.explainingNodeId === selectedNode.id}
                explanation={activeExplanation}
                onExplain={() => void ai.explainNode(selectedNode)}
              />
            ) : selectedMacro ? <MacroInspector chapter={selectedMacro} onSelect={selectFromStage} />
              : <p className="pad dim">Nothing selected. Click an object in the preview, timeline or graph.</p>}
          </ErrorBoundary>
        </aside>

        {drawer === 'blocks' && <PanelResizeHandle side="library" value={panelSizes.library} style={{ left: 52 + panelSizes.library }} onResize={resizePanelTo} />}
        <PanelResizeHandle side="inspector" value={panelSizes.inspector} style={{ right: panelSizes.inspector }} onResize={resizePanelTo} />
      </main>

      {lifecycle.openingExample && (
        <div className="workspace-busy" role="status">
          <LoaderCircle className="spin" size={16} aria-hidden="true" /> Opening example…
        </div>
      )}

      <StatusBar
        message={message}
        job={rendering.job}
        renderActive={rendering.renderActive}
        renderElapsed={rendering.renderElapsed}
        problems={blocking || problems.length}
        blockCount={nodes.length}
        size={sceneExport.detail}
        remoteRenderer={remoteRenderer}
        health={rendering.healthQuery.data}
        onDismiss={() => setMessage(null)}
        onShowProblem={() => { if (blocking) nextProblem(1); else if (problems[0]) focusIssue({ code: 'graph.problem', message: nodeIssues[problems[0].id]?.[0] ?? '', nodeId: problems[0].id }); }}
      />

      <SaveTemplateDialog
        open={lifecycle.saveTemplateOpen}
        defaultProjectName={lifecycle.projectName}
        saving={lifecycle.savingTemplate}
        onClose={() => lifecycle.setSaveTemplateOpen(false)}
        onSave={lifecycle.saveTemplate}
      />

      <Suspense fallback={null}>
        <RendererSettingsDialog
          open={rendererSettingsOpen}
          renderer={renderer}
          health={rendering.healthQuery.data}
          selectedBackend={rendering.backendChoice}
          selectedFormulas={rendering.formulaChoice}
          onClose={() => setRendererSettingsOpen(false)}
          onSaved={(updated, backend, formulas) => {
            rendering.setRendererBackend(updated ? null : backend);
            rendering.setFormulas(updated ? null : formulas);
            setMessage({
              kind: 'success',
              text: updated
                ? `Renderer updated: ${updated.mode === 'remote' ? (updated.name ?? 'Remote') : 'Local'} · ${backendName(backend)}.`
                : `This session renders with ${backendName(backend)}.`,
            });
          }}
        />
      </Suspense>
      {authoring.overlays}
    </div>
    </BlockActionsContext.Provider>
    </LiveProvider>
  );
}

function App({ sessionControl }: { sessionControl?: ReactNode }) {
  return (
    <ReactFlowProvider>
      <StudioWorkspace sessionControl={sessionControl} />
    </ReactFlowProvider>
  );
}

export default App;
