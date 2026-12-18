import '@xyflow/react/dist/style.css';
import { lazy, Suspense, useCallback, useLayoutEffect, useMemo, useRef, useState, type CSSProperties, type ReactNode } from 'react';
import { ReactFlowProvider, useReactFlow } from '@xyflow/react';
import { Activity, AlertCircle, ClipboardPaste, Copy, Gauge, LoaderCircle, Redo2, Shapes, Undo2, X } from 'lucide-react';
import { GraphCanvas } from './components/canvas/GraphCanvas';
import { WorkspaceDock } from './components/dock/WorkspaceDock';
import { ErrorBoundary } from './components/ErrorBoundary';
import { Inspector } from './components/inspector/Inspector';
import { PanelResizeHandle } from './components/layout/PanelResizeHandle';
import { StatusFooter } from './components/layout/StatusFooter';
import { ToastBanner } from './components/layout/ToastBanner';
import { TopBar } from './components/layout/TopBar';
import { ComponentLibraryPanel } from './components/library/ComponentLibraryPanel';
import { SaveTemplateDialog } from './components/library/SaveTemplateDialog';
import { PreviewPanel } from './components/preview/PreviewPanel';
import { useAiOrchestration } from './hooks/useAiOrchestration';
import { useDiagnosticNavigation } from './hooks/useDiagnosticNavigation';
import { usePanelLayout } from './hooks/usePanelLayout';
import { useParabolaLesson } from './hooks/useParabolaLesson';
import { useRenderAndPreview } from './hooks/useRenderAndPreview';
import { useStudioTransport } from './hooks/useStudioTransport';
import { useWorkspaceLifecycle } from './hooks/useWorkspaceLifecycle';
import { useWorkspaceShortcuts } from './hooks/useWorkspaceShortcuts';
import { chooseNodeScreenPosition } from './nodePlacement';
import { exportFormat } from './renderStatus';
import { sceneRevision, type SceneRevisionIdentity } from './sceneRevision';
import { getComponentById, useStudio } from './store';
import { compositionDuration } from './transport/studioTransport';
import type { SceneDocument } from './types';
import { deepEqual } from './utils/deepEqual';
import { apiGraph, IS_MAC } from './workspace/projectDocuments';
import type { BusyAction, DockTab, WorkspaceMessage } from './workspace/types';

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

const EMPTY_SCENES: SceneDocument[] = [];
const RendererSettingsDialog = lazy(() => import('./components/renderer/RendererSettingsDialog'));

function StudioWorkspace({ sessionControl }: { sessionControl?: ReactNode }) {
  const { screenToFlowPosition } = useReactFlow();
  const flowCanvasRef = useRef<HTMLDivElement | null>(null);
  const librarySearchRef = useRef<HTMLInputElement>(null);

  const nodes = useStudio((state) => state.nodes);
  const edges = useStudio((state) => state.edges);
  const timeline = useStudio((state) => state.timeline);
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
  const addNode = useStudio((state) => state.addNode);
  const setTimeline = useStudio((state) => state.setTimeline);
  const addAudioClip = useStudio((state) => state.addAudioClip);
  const updateAudioClip = useStudio((state) => state.updateAudioClip);
  const removeAudioClip = useStudio((state) => state.removeAudioClip);
  const setScene = useStudio((state) => state.setScene);
  const updateParameters = useStudio((state) => state.updateParameters);
  const removeNodes = useStudio((state) => state.removeNodes);

  const [playheadTime, setPlayheadTime] = useState(0);
  const [dockTab, setDockTab] = useState<DockTab>('Timeline');
  const [message, setMessage] = useState<WorkspaceMessage | null>(null);
  const [busy, setBusy] = useState<BusyAction>(null);
  const [rendererSettingsOpen, setRendererSettingsOpen] = useState(false);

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
    setPlayheadTime,
    onResetPreviewForExample,
    setParabolaLesson: lesson.setParabolaLesson,
  });

  const currentGraph = useMemo(() => apiGraph(nodes, edges), [nodes, edges]);
  const currentIdentity = useMemo<SceneRevisionIdentity>(() => {
    const projectId = currentProject?.id ?? lifecycle.activeDraftKey ?? 'unsaved';
    return {
      projectId,
      sceneId: lifecycle.currentSceneId,
      revision: sceneRevision(projectId, lifecycle.currentSceneId, currentGraph, timeline, scene),
    };
  }, [currentProject?.id, lifecycle.activeDraftKey, lifecycle.currentSceneId, currentGraph, timeline, scene]);

  // The same scene exported at the other render quality, as a one-off 1080p export is.
  const otherQualityIdentity = useMemo<SceneRevisionIdentity>(() => ({
    ...currentIdentity,
    revision: sceneRevision(
      currentIdentity.projectId,
      currentIdentity.sceneId,
      currentGraph,
      timeline,
      { ...scene, quality: scene.quality === 'production' ? 'preview' : 'production' },
    ),
  }), [currentIdentity, currentGraph, timeline, scene]);

  const rendering = useRenderAndPreview({
    currentGraph,
    currentIdentity,
    otherQualityIdentity,
    audioTracks,
    currentSceneId: lifecycle.currentSceneId,
    activeDraftKeyRef: lifecycle.activeDraftKeyRef,
    latestDraftProjectRef: lifecycle.latestDraftProjectRef,
    projectNameRef: lifecycle.projectNameRef,
    playheadTime,
    setPlayheadTime,
    setBusy,
    setMessage,
    setDockTab,
    onPreviewFrameReady: lesson.notifyPreviewFrame,
    onRenderSucceeded: lesson.notifyRenderJob,
  });

  useLayoutEffect(() => {
    resetPreviewRef.current = rendering.resetPreviewForExample;
  }, [rendering.resetPreviewForExample]);

  const diagnostics = useDiagnosticNavigation({
    currentIdentity,
    flowCanvasRef,
    setPlayheadTime,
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
    renderStale: rendering.renderStale,
    persistCurrentDraft: lifecycle.persistCurrentDraft,
    setMessage,
    setDockTab,
  });

  const timelineEnd = useMemo(
    () => timeline.reduce((max, event) => Math.max(max, event.start + event.duration), 0),
    [timeline],
  );
  const transportDuration = useMemo(
    () => Math.max(4, compositionDuration(timelineEnd, audioTracks)),
    [audioTracks, timelineEnd],
  );
  const mediaActive = rendering.previewMode === 'manim'
    && !rendering.previewFrameCurrent
    && rendering.job?.status === 'succeeded'
    && Boolean(rendering.job.artifactUrl);
  const transport = useStudioTransport({
    projectId: currentProject?.id ?? null,
    sceneId: lifecycle.currentSceneId,
    duration: transportDuration,
    frameRate: scene.frameRate,
    audioTracks,
    playheadTime,
    setPlayheadTime,
    previewVideoRef: rendering.previewVideoRef,
    mediaActive,
    mediaKey: mediaActive ? (rendering.job?.id ?? null) : null,
  });

  const selectFromStage = useCallback((nodeId: string | null) => {
    const state = useStudio.getState();
    if (state.nodes.some((node) => Boolean(node.selected) !== (node.id === nodeId))) {
      state.setNodes(state.nodes.map((node) => {
        const selected = node.id === nodeId;
        return Boolean(node.selected) === selected ? node : { ...node, selected };
      }));
    }
    state.setSelectedNodeId(nodeId);
  }, []);

  useWorkspaceShortcuts({
    openingExample: lifecycle.openingExample,
    librarySearchRef,
    onSave: lifecycle.save,
    onCompile: rendering.compile,
    transport,
  });

  const addById = useCallback((id: string, position?: { x: number; y: number }) => {
    const components = lifecycle.componentsQuery.data;
    const component = components ? getComponentById(components, id) : undefined;
    if (!component) return;
    const canvas = flowCanvasRef.current?.querySelector<HTMLElement>('.react-flow__pane');
    const nextPosition = position ?? (
      canvas
        ? screenToFlowPosition(chooseNodeScreenPosition(
          canvas.getBoundingClientRect(),
          Array.from(flowCanvasRef.current?.querySelectorAll<HTMLElement>('.react-flow__node') ?? [])
            .map((node) => node.getBoundingClientRect()),
          flowCanvasRef.current?.querySelector<HTMLElement>('.react-flow__minimap')?.getBoundingClientRect() ?? null,
        ))
        : { x: 24, y: 24 }
    );
    setSelectedNodeId(addNode(component, nextPosition));
  }, [addNode, lifecycle.componentsQuery.data, screenToFlowPosition, setSelectedNodeId]);

  const addTimelineEvent = useCallback((nodeId: string) => {
    const end = timeline.reduce((value, event) => Math.max(value, event.start + event.duration), 0);
    setTimeline([...timeline, { id: crypto.randomUUID(), nodeId, start: end, duration: 1, easing: 'linear' }]);
  }, [setTimeline, timeline]);

  const deleteTimelineEvent = useCallback(
    (eventId: string) => setTimeline(timeline.filter((event) => event.id !== eventId)),
    [setTimeline, timeline],
  );

  // Check failures first: the workspace never boots without components and projects.
  if (lifecycle.componentsQuery.isError || lifecycle.projectsQuery.isError) {
    return (
      <div className="loading-screen error-screen" role="alert">
        <div className="error-screen-message">
          <AlertCircle /> API connection failed. Start the FastAPI service, then retry.
        </div>
        <div className="error-screen-actions">
          <button
            className="button button-outline compact"
            onClick={() => {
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
        <div className="brand-mark"><Shapes size={20} /></div>
        <LoaderCircle className="spin" size={18} /> Preparing Manim Studio workspace…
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

  return (
    <div className="studio-shell">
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
        renderUnavailable={renderUnavailable}
        sceneExport={sceneExport}
        rendererBackend={rendering.rendererBackend}
        remoteRenderer={remoteRenderer}
        health={rendering.healthQuery.data}
        examples={lifecycle.examplesQuery.data ?? []}
        projects={lifecycle.projectsQuery.data ?? []}
        projectsWithDrafts={projectsWithDrafts}
        recoverableStandaloneDrafts={recoverableStandaloneDrafts}
        sessionControl={sessionControl}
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
        onRender={() => void rendering.render()}
        onOpenRendererSettings={() => setRendererSettingsOpen(true)}
      />

      <ToastBanner message={message} onDismiss={() => setMessage(null)} />

      <main
        className="workspace-grid"
        inert={lifecycle.openingExample}
        aria-busy={lifecycle.openingExample}
        style={{
          '--library-panel-width': `${panelSizes.library}px`,
          '--inspector-panel-width': `${panelSizes.inspector}px`,
        } as CSSProperties}
      >
        <ComponentLibraryPanel
          components={lifecycle.componentsQuery.data ?? []}
          savedComponents={lifecycle.savedComponentsQuery.data ?? []}
          savedComponentsLoading={lifecycle.savedComponentsQuery.isLoading}
          savedComponentsError={lifecycle.savedComponentsQuery.isError}
          hasNodes={nodes.length > 0}
          searchInputRef={librarySearchRef}
          onOpenSaveTemplate={() => lifecycle.setSaveTemplateOpen(true)}
          onAddComponent={(id) => addById(id)}
          onInsertTemplate={(item) => void lifecycle.insertTemplate(item)}
          onRemoveTemplate={(item) => void lifecycle.removeTemplate(item)}
        />

        <PanelResizeHandle side="library" value={panelSizes.library} onResize={resizePanelTo} />

        <section className="canvas-panel panel">
          <div className="canvas-toolbar">
            <div className="canvas-location">
              <span className="canvas-icon"><Shapes size={15} /></span>
              <div>
                <strong>Scene graph</strong>
                <small>{nodes.length} nodes <span>·</span> {edges.length} connections</small>
              </div>
            </div>
            <div className="canvas-tools">
              <button className="icon-button" aria-label="Undo" title="Undo · Ctrl+Z" disabled={!canUndo} onClick={() => useStudio.getState().undo()}>
                <Undo2 size={14} />
              </button>
              <button className="icon-button" aria-label="Redo" title="Redo · Ctrl+Shift+Z" disabled={!canRedo} onClick={() => useStudio.getState().redo()}>
                <Redo2 size={14} />
              </button>
              <button
                className="icon-button"
                aria-label="Copy selected nodes"
                title="Copy · Ctrl+C"
                onClick={() => {
                  const state = useStudio.getState();
                  const selected = state.nodes.filter((node) => node.selected).map((node) => node.id);
                  state.copyNodes(selected.length ? selected : state.selectedNodeId ? [state.selectedNodeId] : []);
                }}
              >
                <Copy size={13} />
              </button>
              <button className="icon-button" aria-label="Paste nodes" title="Paste · Ctrl+V" disabled={!canPaste} onClick={() => useStudio.getState().pasteNodes()}>
                <ClipboardPaste size={14} />
              </button>
              <span className="hint-chip"><span className="keycap">SPACE</span> pan</span>
              <span className="hint-chip"><span className="keycap">{IS_MAC ? '⌘' : 'Ctrl'}</span> + <span className="keycap">↵</span> compile</span>
              <button className="icon-button" aria-label="Clear selection" title="Clear selection" onClick={diagnostics.clearSelection}>
                <X size={15} />
              </button>
            </div>
          </div>

          <ErrorBoundary inline fallbackTitle="Canvas error">
            <GraphCanvas
              components={lifecycle.componentsQuery.data ?? []}
              onSelect={setSelectedNodeId}
              onRemove={removeNodes}
              canvasRef={flowCanvasRef}
            />
          </ErrorBoundary>

          <div className="canvas-statusbar">
            <span><span className="live-dot" /> Graph ready</span>
            <span className="statusbar-right">
              <Activity size={12} /> {nodes.length} nodes <i /> {edges.length} edges <i /> React Flow
            </span>
          </div>
        </section>

        <PanelResizeHandle side="inspector" value={panelSizes.inspector} onResize={resizePanelTo} />

        <aside className="inspector-panel">
          <PreviewPanel
            previewMode={rendering.previewMode}
            onPreviewModeChange={rendering.setPreviewMode}
            scene={scene}
            onSceneQualityChange={(quality) => setScene({ ...scene, quality })}
            currentGraph={currentGraph}
            timeline={timeline}
            nodes={nodes}
            selectedNodeId={selectedNodeId}
            currentIdentity={currentIdentity}
            playheadTime={playheadTime}
            playing={transport.state.playing}
            transportAttached={mediaActive}
            onPlayheadTimeChange={transport.seek}
            onStageSelect={selectFromStage}
            onCommitParameters={updateParameters}
            previewVideoRef={rendering.previewVideoRef}
            previewFrame={rendering.previewFrame}
            previewFrameUrl={rendering.previewFrameUrl}
            previewFrameCurrent={rendering.previewFrameCurrent}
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
            renderUnavailable={renderUnavailable}
            renderBlocked={renderBlocked}
            rendererBackend={rendering.rendererBackend}
            remoteRenderer={remoteRenderer}
            busy={busy}
            sceneExport={sceneExport}
            finalExport={finalExport}
            canExportFinal={canExportFinal}
            twinCheck={rendering.twinCheck}
            twinChecking={rendering.twinChecking}
            assistantRepairing={ai.assistantRepairing}
            activeParabolaLesson={lesson.activeParabolaLesson}
            onPreviewFrame={(time) => void rendering.previewFrameAtPlayhead(time)}
            onCheckLayout={() => void rendering.checkLayout()}
            onDismissTwinCheck={() => rendering.setTwinCheck(null)}
            onCancelRender={() => void rendering.cancelRender()}
            onOpenLogs={() => setDockTab('Logs')}
            onFocusIssue={diagnostics.focusValidationIssue}
            onJumpToVisualFinding={(finding) => rendering.jumpToVisualFinding(finding, diagnostics.focusValidationIssue)}
            canRepairVisualFinding={ai.canRepairVisualFinding}
            onRepairVisualFinding={(index) => void ai.repairVisualFinding(index)}
            onRender={() => void rendering.render()}
            onRenderFinal={() => void rendering.render({ quality: 'production' })}
            onOpenRendererSettings={() => setRendererSettingsOpen(true)}
          />

          <section className="properties-panel panel">
            <div className="panel-heading compact-heading">
              <div>
                <span className="eyebrow">DETAILS</span>
                <h2>Properties</h2>
              </div>
              {selectedNode && <span className="selected-badge">Selected</span>}
            </div>
            <ErrorBoundary inline fallbackTitle="Inspector error">
              {selectedNode ? (
                <Inspector
                  node={selectedNode}
                  issue={diagnostics.focusedIssue?.nodeId === selectedNode.id ? diagnostics.focusedIssue : undefined}
                  onAddTimeline={() => addTimelineEvent(selectedNode.id)}
                  canExplain={Boolean(rendering.healthQuery.data?.llmConfigured)}
                  explaining={ai.explainingNodeId === selectedNode.id}
                  explanation={activeExplanation}
                  onExplain={() => void ai.explainNode(selectedNode)}
                />
              ) : (
                <div className="inspector-empty">
                  <div className="inspector-empty-icon"><Gauge size={17} /></div>
                  <strong>Nothing selected</strong>
                  <span>Choose a node to edit its parameters and connections.</span>
                </div>
              )}
            </ErrorBoundary>
          </section>
        </aside>
      </main>

      <WorkspaceDock
        dockTab={dockTab}
        onDockTabChange={setDockTab}
        openingExample={lifecycle.openingExample}
        nodes={nodes}
        edges={edges}
        timeline={timeline}
        audioTracks={audioTracks}
        projectName={lifecycle.projectName}
        selectedNodeId={selectedNodeId}
        playheadTime={playheadTime}
        transport={transport}
        onPlayheadChange={transport.seek}
        onTimelineChange={setTimeline}
        onAddAudioClip={addAudioClip}
        onUpdateAudioClip={updateAudioClip}
        onRemoveAudioClip={removeAudioClip}
        onAssetCreated={lifecycle.registerProjectAsset}
        onMessage={setMessage}
        onSelectNode={setSelectedNodeId}
        onDeleteTimelineEvent={deleteTimelineEvent}
        focusedIssue={diagnostics.focusedIssue}
        currentProject={currentProject}
        currentSceneId={lifecycle.currentSceneId}
        currentGraph={currentGraph}
        currentIdentity={currentIdentity}
        dirty={dirty}
        components={lifecycle.componentsQuery.data ?? []}
        health={rendering.healthQuery.data}
        compiledCode={rendering.compiledCode}
        compiledStale={rendering.compiledStale}
        compileIssues={rendering.compileIssues}
        sourceMap={rendering.currentOutput?.sourceMap}
        mathFindings={rendering.mathFindings}
        renderStale={rendering.renderStale}
        job={rendering.job}
        renderActive={rendering.renderActive}
        busy={busy}
        logs={rendering.logs}
        storage={rendering.storageQuery.data}
        storageLoading={rendering.storageQuery.isLoading}
        storageError={rendering.storageQuery.isError}
        renderHistory={rendering.renderHistoryQuery.data ?? []}
        renderHistoryLoading={rendering.renderHistoryQuery.isLoading}
        renderHistoryError={rendering.renderHistoryQuery.isError}
        deletingRenderId={rendering.deletingRenderId}
        assets={lifecycle.assets}
        assetUploading={lifecycle.assetUploading}
        pipelineRun={ai.pipelineRun}
        hasApprovedPipeline={Boolean(ai.approvedPipeline)}
        proposal={ai.proposal}
        proposalDecision={ai.proposalDecision}
        canCancelDirectProposal={ai.canCancelDirectProposal}
        assistantQuery={ai.assistantQuery}
        onAssistantQueryChange={ai.setAssistantQuery}
        assistantResults={ai.assistantResults}
        assistantLoading={ai.assistantLoading}
        assistantGenerating={ai.assistantGenerating}
        assistantRepairing={ai.assistantRepairing}
        assistantReindexing={ai.assistantReindexing}
        onRefreshHistory={rendering.refreshHistoryAndStorage}
        onSelectHistoricalJob={rendering.selectHistoricalJob}
        onShowHistoricalLogs={rendering.showHistoricalLogs}
        onDeleteRender={(target) => void rendering.deleteRender(target)}
        onUploadAsset={(file) => void lifecycle.uploadAsset(file)}
        onDeleteAsset={(assetId) => void lifecycle.deleteAsset(assetId)}
        onCompile={() => void rendering.compile()}
        onExportCode={rendering.exportCode}
        onRepairGraph={() => void ai.repairGraph()}
        onFocusIssue={diagnostics.focusValidationIssue}
        onFocusMathField={diagnostics.focusMathField}
        onCancelRender={() => void rendering.cancelRender()}
        onCancelPipeline={ai.cancelPipeline}
        onRenderApprovedFinal={() => {
          if (ai.approvedPipeline) void rendering.render({ approval: ai.approvedPipeline });
        }}
        onApplyProposal={(commit, candidateJobId) => void ai.applyProposal(commit, candidateJobId)}
        onRejectProposal={() => void ai.rejectProposal()}
        onRepairProposalCandidate={(index) => void ai.repairProposalCandidate(index)}
        onCancelDirectProposal={() => ai.stopPendingProposal('cancelled')}
        onSearchSubmit={ai.runSearch}
        onSuggestAnimations={() => void ai.suggestAnimations()}
        onGenerateGraph={() => void ai.generateGraph()}
        onCreateAnimation={() => void ai.createAnimation()}
        onReindexKnowledge={(includeUpstream) => void ai.reindexKnowledge(includeUpstream)}
        onAddComponent={(id) => addById(id)}
      />

      {lifecycle.openingExample && (
        <div className="workspace-busy" role="status">
          <LoaderCircle className="spin" size={16} aria-hidden="true" /> Opening example…
        </div>
      )}

      <StatusFooter remoteRenderer={remoteRenderer} health={rendering.healthQuery.data} />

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
          selectedBackend={rendering.rendererBackend}
          onClose={() => setRendererSettingsOpen(false)}
          onSaved={(updated, backend) => {
            rendering.setRendererBackend(updated ? null : backend);
            setMessage({
              kind: 'success',
              text: updated
                ? `Renderer updated: ${updated.mode === 'remote' ? (updated.name ?? 'Remote') : 'Local'} · ${backend === 'opengl' ? 'OpenGL GPU' : 'Cairo CPU'}.`
                : `Session render backend set to ${backend === 'opengl' ? 'OpenGL GPU' : 'Cairo CPU'}.`,
            });
          }}
        />
      </Suspense>
    </div>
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
