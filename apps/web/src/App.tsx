import { useCallback, useEffect, useMemo, useRef, useState, type ChangeEvent, type CSSProperties, type FormEvent, type ReactNode } from 'react';
import { ReactFlowProvider, useReactFlow } from '@xyflow/react';
import { Activity, AlertCircle, ArrowDownToLine, ArrowUpFromLine, Check, ChevronDown, CircleHelp, ClipboardPaste, Clock3, Code2, Copy, FilePlus2, FolderOpen, Gauge, History as HistoryIcon, LoaderCircle, Pencil, Play, Plus, Redo2, Save, Search, Shapes, Sparkles, Terminal, Trash2, Undo2, Video, X } from 'lucide-react';
import { api, ApiError, browserWorkspace } from './api';
import { activeDraftKey as getActiveDraftKey, deleteWorkspaceDraft, listWorkspaceDrafts, newDraftKey, projectDraftKey, readWorkspaceDraft, setActiveDraftKey, writeWorkspaceDraft, type WorkspaceDraft } from './drafts';
import { getEditorShortcut } from './keyboard';
import { useModalFocus } from './modalFocus';
import { projectSavedMessage, workspaceLabel } from './workspaceLabels';
import { DEFAULT_PANEL_SIZES, parsePanelSizes, setPanelSize, type PanelSide, type PanelSizes } from './panelLayout';
import { chooseNodeScreenPosition } from './nodePlacement';
import { blobToBase64, isBase64 } from './portableAssets';
import ProposalReview from './components/proposals/ProposalReview';
import { toProjectDocument, useStudio } from './store';
import { proposalRecoveryRevision, sceneRevision, sameSceneRevision, type SceneRevisionIdentity } from './sceneRevision';
import { forgetProposalRun, readProposalRun, rememberProposalRun } from './proposalRecovery';
import { renderStageLabel, sceneOutputKey, updateSceneOutputMap, type SceneOutput } from './sceneOutputs';
import ApproximatePreview from './components/preview/ApproximatePreview';
import VisualChecks from './components/preview/VisualChecks';
import type { GraphProposalReview, PipelineRun, TwinReport, NodeExplanation, ProjectAsset, ProjectDocument, RenderJob, SavedGraphComponentSummary, SceneConfig, SceneDocument, SearchResult, StoredRender, StudioNode, ValidationIssue, VisualFinding } from './types';
import { validationFocusTarget } from './validationFocus';
import { type PendingProjectAsset, type PortableProjectFile, projectFromApi, makeStarterGraph, apiGraph, captureSceneIdentity, sceneIdForDraft, proposalScene, fileSlug, IS_MAC, portableAssetFile } from './workspace/projectDocuments';
import { useStudioQueryComponents, useStudioQueryProjects, useStudioQueryExamples, useStudioQuerySavedComponents, useStudioQueryHealth, useStudioQueryRenderer, useStudioQueriesRenders, useStudioQueryRenderHistory, useStudioQueryAccountStorage } from './workspace/queries';
import { PanelResizeHandle } from './components/layout/PanelResizeHandle';
import { LibraryItem } from './components/library/LibraryItem';
import { GraphCanvas } from './components/canvas/GraphCanvas';
import { Inspector } from './components/inspector/Inspector';
import { TimelineEditor } from './components/timeline/TimelineEditor';
import { SceneRevisionHistory, RenderHistoryPanel, StoragePanel, storedRenderLabel } from './components/dock/HistoryPanels';
import { formatBytes } from './components/dock/AssetsPanel';
import { CodePanel } from './components/dock/CodePanel';
import { AssetsPanel } from './components/dock/AssetsPanel';
import { SearchPanel } from './components/dock/SearchPanel';
import { LogsPanel } from './components/dock/LogsPanel';
import PipelineRunPanel, { isPipelineActive } from './components/pipeline/PipelineRunPanel';
import TwinSummary from './components/pipeline/TwinSummary';
import { exportFormat, formatElapsed, useElapsedSeconds } from './renderStatus';

const DOCK_TABS = ['Timeline', 'History', 'Assets', 'Code', 'AI Search', 'Logs'] as const;
const EMPTY_SCENES: SceneDocument[] = [];
const EMPTY_ISSUES: ValidationIssue[] = [];
type DockTab = typeof DOCK_TABS[number];
type ParabolaLesson = { projectId: string; shiftNodeId: string; baselineShiftY: number; step: 'select-shift' | 'change-shift' | 'preview' | 'export' | 'complete' };
type DiagnosticFocus = { identity: SceneRevisionIdentity; issue: ValidationIssue };

function StudioWorkspace({ sessionControl }: { sessionControl?: ReactNode }) {
  const { screenToFlowPosition, getNode, setCenter, fitView } = useReactFlow();
  const flowCanvasRef = useRef<HTMLDivElement | null>(null);
  const componentsQuery = useStudioQueryComponents();
  const projectsQuery = useStudioQueryProjects();
  const examplesQuery = useStudioQueryExamples();
  const savedComponentsQuery = useStudioQuerySavedComponents();
  const healthQuery = useStudioQueryHealth();
  const rendererQuery = useStudioQueryRenderer();
  const nodes = useStudio((state) => state.nodes);
  const edges = useStudio((state) => state.edges);
  const timeline = useStudio((state) => state.timeline);
  const [playheadTime, setPlayheadTime] = useState(0);
  const [previewMode, setPreviewMode] = useState<'manim' | 'approximate'>('manim');
  const previewVideoRef = useRef<HTMLVideoElement>(null);
  const [previewFrame, setPreviewFrame] = useState<{ blob: Blob; time: number; durationMs: number; identity: SceneRevisionIdentity } | null>(null);
  const [previewFrameUrl, setPreviewFrameUrl] = useState<string | null>(null);
  // The still being rendered: its playhead time and when the request started, for the elapsed-time readout.
  const [previewFrameRequest, setPreviewFrameRequest] = useState<{ time: number; startedAt: number } | null>(null);
  const previewFrameLoading = previewFrameRequest !== null;
  const previewFrameElapsed = useElapsedSeconds(previewFrameRequest?.startedAt ?? null);
  // The first Manim render after the API starts can take minutes; once one finishes here, later ones skip the note.
  const [manimWarm, setManimWarm] = useState(false);
  const [previewFrameError, setPreviewFrameError] = useState<string | null>(null);
  const previewFrameRequestRef = useRef(0);
  const [openingExample, setOpeningExample] = useState(false);
  const [parabolaLesson, setParabolaLesson] = useState<ParabolaLesson | null>(null);
  const scene = useStudio((state) => state.scene);
  const currentProject = useStudio((state) => state.project);
  const renderHistoryQuery = useStudioQueryRenderHistory(currentProject?.id);
  const storageQuery = useStudioQueryAccountStorage();
  const refetchStorage = storageQuery.refetch;
  const refetchRenderHistory = renderHistoryQuery.refetch;
  const [deletingRenderId, setDeletingRenderId] = useState<string | null>(null);
  const dirty = useStudio((state) => state.dirty);
  const canUndo = useStudio((state) => state.historyPast.length > 0);
  const canRedo = useStudio((state) => state.historyFuture.length > 0);
  const canPaste = useStudio((state) => Boolean(state.clipboard?.nodes.length));
  const projectScenes = useStudio((state) => state.project?.scenes ?? EMPTY_SCENES);
  const activeSceneId = useStudio((state) => state.project?.activeSceneId ?? '');
  const selectedNodeId = useStudio((state) => state.selectedNodeId);
  const setComponents = useStudio((state) => state.setComponents);
  const setSelectedNodeId = useStudio((state) => state.setSelectedNodeId);
  const setNodes = useStudio((state) => state.setNodes);
  const setEdges = useStudio((state) => state.setEdges);
  const addNode = useStudio((state) => state.addNode);
  const setTimeline = useStudio((state) => state.setTimeline);
  const setScene = useStudio((state) => state.setScene);
  const loadProject = useStudio((state) => state.loadProject);
  const selectScene = useStudio((state) => state.selectScene);
  const markSaved = useStudio((state) => state.markSaved);
  const removeNodes = useStudio((state) => state.removeNodes);
  const [projectName, setProjectName] = useState('Circle transformation');
  const projectNameRef = useRef(projectName);
  projectNameRef.current = projectName;
  const activeDraftKeyRef = useRef<string | null>(null);
  const latestDraftProjectRef = useRef<ProjectDocument | null>(null);
  const [recoverableDrafts, setRecoverableDrafts] = useState<WorkspaceDraft[]>([]);
  const [dockTab, setDockTab] = useState<DockTab>('Timeline');
  const [diagnosticFocus, setDiagnosticFocus] = useState<DiagnosticFocus | null>(null);
  const [search, setSearch] = useState('');
  const [category, setCategory] = useState('All');
  const [subcategory, setSubcategory] = useState('All');
  const [sceneOutputs, setSceneOutputs] = useState<Record<string, SceneOutput>>({});
  // When this tab started the active render, and the quality each render it started was exported at.
  const [renderClock, setRenderClock] = useState<{ jobId: string; startedAt: number } | null>(null);
  const [exportQualities, setExportQualities] = useState<Record<string, SceneConfig['quality']>>({});
  const [logs, setLogs] = useState('Render output will appear here.');
  const [message, setMessage] = useState<{ kind: 'error' | 'success'; text: string } | null>(null);
  const [assistantQuery, setAssistantQuery] = useState('');
  const [assistantResults, setAssistantResults] = useState<SearchResult[]>([]);
  const [assistantLoading, setAssistantLoading] = useState(false);
  const [explainingNodeId, setExplainingNodeId] = useState<string | null>(null);
  const [nodeExplanation, setNodeExplanation] = useState<{ nodeId: string; parametersKey: string; value: NodeExplanation } | null>(null);
  const [assistantGenerating, setAssistantGenerating] = useState(false);
  const [assistantRepairing, setAssistantRepairing] = useState(false);
  const pendingProposal = useRef<{ id: string; identity: SceneRevisionIdentity; controller: AbortController } | null>(null);
  const [proposal, setProposal] = useState<{ review: GraphProposalReview; identity: SceneRevisionIdentity } | null>(null);
  const [proposalDecision, setProposalDecision] = useState<'apply' | 'reject' | null>(null);
  const [pipelineRun, setPipelineRun] = useState<PipelineRun | null>(null);
  const [pipelineWatch, setPipelineWatch] = useState<{ id: string; identity: SceneRevisionIdentity; recovery: SceneRevisionIdentity } | null>(null);
  const [pipelineApproval, setPipelineApproval] = useState<{ runId: string; identity: SceneRevisionIdentity } | null>(null);
  const [twinCheck, setTwinCheck] = useState<{ identity: SceneRevisionIdentity; report: TwinReport } | null>(null);
  const [twinChecking, setTwinChecking] = useState(false);
  const [assets, setAssets] = useState<ProjectAsset[]>([]);
  const [pendingImportAssets, setPendingImportAssets] = useState<PendingProjectAsset[]>([]);
  const [assetUploading, setAssetUploading] = useState(false);
  const [assistantReindexing, setAssistantReindexing] = useState(false);
  const [busy, setBusy] = useState<'save' | 'compile' | 'render' | null>(null);
  const [savingTemplate, setSavingTemplate] = useState(false);
  const [saveTemplateOpen, setSaveTemplateOpen] = useState(false);
  const [templateName, setTemplateName] = useState('');
  const [templateDescription, setTemplateDescription] = useState('');
  const [templateTags, setTemplateTags] = useState('');
  const [booted, setBooted] = useState(false);
  const [libraryHelpOpen, setLibraryHelpOpen] = useState(false);
  const [panelSizes, setPanelSizes] = useState<PanelSizes>(() => {
    try {
      return parsePanelSizes(localStorage.getItem('manim-studio.panel-sizes'));
    } catch {
      return DEFAULT_PANEL_SIZES;
    }
  });
  const resizePanelTo = useCallback((side: PanelSide, value: number) => {
    setPanelSizes((current) => setPanelSize(current, side, value));
  }, []);
  const importRef = useRef<HTMLInputElement>(null);
  const templateDialogRef = useRef<HTMLFormElement>(null);
  const closeTemplateDialog = useCallback(() => setSaveTemplateOpen(false), []);
  useModalFocus(saveTemplateOpen, templateDialogRef, closeTemplateDialog, !savingTemplate);
  const librarySearchRef = useRef<HTMLInputElement>(null);
  const newDraftsCache = useCallback(() => setRecoverableDrafts(listWorkspaceDrafts()), []);
  const persistCurrentDraft = useCallback(() => {
    const key = activeDraftKeyRef.current;
    if (!key) return;
    const state = useStudio.getState();
    const name = projectNameRef.current;
    if (state.project && !state.dirty && state.project.name === name) {
      deleteWorkspaceDraft(key);
      setActiveDraftKey(key);
      latestDraftProjectRef.current = state.project;
      newDraftsCache();
      return;
    }

    const document = toProjectDocument(state, name, state.project ?? latestDraftProjectRef.current);
    latestDraftProjectRef.current = document;
    const draft: WorkspaceDraft = {
      key,
      projectId: state.project?.id ?? null,
      projectName: name,
      project: document,
      dirty: state.dirty || !state.project || state.project.name !== name,
      updatedAt: new Date().toISOString(),
    };
    if (writeWorkspaceDraft(draft)) {
      setActiveDraftKey(key);
      newDraftsCache();
    }
  }, [newDraftsCache]);

  const restoreDraft = useCallback((original: WorkspaceDraft) => {
    const missingProject = original.projectId && projectsQuery.data
      && !projectsQuery.data.some((project) => project.id === original.projectId);
    let draft = original;
    if (missingProject) {
      const id = crypto.randomUUID();
      draft = { ...original, key: newDraftKey(id), projectId: null, dirty: true,
        project: { ...original.project, id, assets: [] } };
      if (writeWorkspaceDraft(draft)) {
        setActiveDraftKey(draft.key);
        deleteWorkspaceDraft(original.key);
      }
    } else {
      setActiveDraftKey(draft.key);
    }
    activeDraftKeyRef.current = draft.key;
    loadProject(draft.project);
    latestDraftProjectRef.current = useStudio.getState().project;
    if (!draft.projectId) useStudio.setState({ project: null, dirty: draft.dirty });
    else useStudio.setState({ dirty: draft.dirty });
    setProjectName(draft.projectName);
    return missingProject
      ? `Recovered ${draft.projectName} as an unsaved copy. Save to add it to your library.${original.project.assets?.length ? ' Upload the original asset files after saving.' : ''}`
      : null;
  }, [loadProject, projectsQuery.data]);

  const currentSceneId = activeSceneId || sceneIdForDraft(latestDraftProjectRef.current, activeDraftKeyRef.current);
  const currentOutputKey = sceneOutputKey({ projectId: currentProject?.id ?? activeDraftKeyRef.current ?? 'unsaved', sceneId: currentSceneId });
  const currentOutput = sceneOutputs[currentOutputKey];
  const compiledCode = currentOutput?.compiledCode ?? '';
  const compileIssues = currentOutput?.compileIssues ?? EMPTY_ISSUES;
  const job = currentOutput?.job ?? null;
  const renderActive = job?.status === 'queued' || job?.status === 'running';
  const renderElapsed = useElapsedSeconds(renderActive && renderClock?.jobId === job?.id ? renderClock.startedAt : null);
  const currentGraph = useMemo(() => apiGraph(nodes, edges), [nodes, edges]);
  const currentIdentity = useMemo<SceneRevisionIdentity>(() => {
    const projectId = currentProject?.id ?? activeDraftKeyRef.current ?? 'unsaved';
    return {
      projectId,
      sceneId: currentSceneId,
      revision: sceneRevision(projectId, currentSceneId, currentGraph, timeline, scene),
    };
  }, [currentProject?.id, currentSceneId, currentGraph, timeline, scene]);
  // The same scene exported at the other render quality, as a one-off 1080p export is.
  const otherQualityIdentity = useMemo<SceneRevisionIdentity>(() => ({
    ...currentIdentity,
    revision: sceneRevision(currentIdentity.projectId, currentIdentity.sceneId, currentGraph, timeline,
      { ...scene, quality: scene.quality === 'production' ? 'preview' : 'production' }),
  }), [currentIdentity, currentGraph, timeline, scene]);
  const approvedPipeline = pipelineApproval && pipelineApproval.runId === pipelineRun?.id
    && sameSceneRevision(pipelineApproval.identity, currentIdentity)
    ? pipelineApproval : null;
  useEffect(() => {
    if (pipelineApproval && !sameSceneRevision(pipelineApproval.identity, currentIdentity)) setPipelineApproval(null);
  }, [currentIdentity, pipelineApproval]);
  const compiledStale = Boolean(currentOutput?.compiledIdentity && !sameSceneRevision(currentOutput.compiledIdentity, currentIdentity));
  // An export at the other render quality still shows the current scene, so only edits make it stale.
  const renderStale = Boolean(currentOutput?.renderIdentity && !sameSceneRevision(currentOutput.renderIdentity, currentIdentity)
    && !sameSceneRevision(currentOutput.renderIdentity, otherQualityIdentity));
  // Node cards show a badge for problems from the last compile, until the scene changes.
  const setNodeIssues = useStudio((state) => state.setNodeIssues);
  useEffect(() => {
    const byNode: Record<string, string[]> = {};
    if (!compiledStale) {
      for (const issue of compileIssues) if (issue.nodeId) (byNode[issue.nodeId] ??= []).push(issue.message);
    }
    setNodeIssues(byNode);
  }, [compileIssues, compiledStale, setNodeIssues]);
  const focusedIssue = sameSceneRevision(diagnosticFocus?.identity, currentIdentity) ? diagnosticFocus?.issue : undefined;
  useEffect(() => {
    if (!focusedIssue?.edgeId || focusedIssue.nodeId) return;
    const wire = flowCanvasRef.current?.querySelector<SVGElement>(
      `.react-flow__edge[data-id="${CSS.escape(focusedIssue.edgeId)}"]`,
    );
    wire?.focus({ preventScroll: true });
  }, [focusedIssue]);
  const mathFindings = currentOutput?.mathIdentity && sameSceneRevision(currentOutput.mathIdentity, currentIdentity)
    ? currentOutput.mathFindings : undefined;
  const previewFrameCurrent = Boolean(previewFrame && sameSceneRevision(previewFrame.identity, currentIdentity)
    && Math.abs(previewFrame.time - playheadTime) < 0.02);
  const activeParabolaLesson = parabolaLesson?.projectId === currentProject?.id ? parabolaLesson : null;

  useEffect(() => {
    if (!parabolaLesson || currentProject?.id !== parabolaLesson.projectId) return;
    const shift = nodes.find((node) => node.id === parabolaLesson.shiftNodeId);
    if (!shift) return;
    if (parabolaLesson.step === 'select-shift' && selectedNodeId === shift.id) {
      setParabolaLesson({ ...parabolaLesson, step: 'change-shift' });
    } else if (parabolaLesson.step === 'change-shift' && Number(shift.data.parameters.y) !== parabolaLesson.baselineShiftY) {
      setParabolaLesson({ ...parabolaLesson, step: 'preview' });
    } else if (parabolaLesson.step === 'preview' && previewFrameCurrent && Math.abs((previewFrame?.time ?? -1) - 5) < 0.02) {
      setParabolaLesson({ ...parabolaLesson, step: 'export' });
    } else if (parabolaLesson.step === 'export' && job?.status === 'succeeded' && job.artifactUrl) {
      setParabolaLesson({ ...parabolaLesson, step: 'complete' });
    }
  }, [currentProject?.id, job?.artifactUrl, job?.status, nodes, parabolaLesson, previewFrame?.time, previewFrameCurrent, selectedNodeId]);
  const updateSceneOutput = useCallback((identity: SceneRevisionIdentity, update: (previous: SceneOutput) => SceneOutput) => {
    setSceneOutputs((outputs) => updateSceneOutputMap(outputs, identity, update));
  }, []);

  useEffect(() => {
    if (componentsQuery.data) setComponents(componentsQuery.data);
  }, [componentsQuery.data, setComponents]);

  useEffect(() => {
    try {
      localStorage.setItem('manim-studio.panel-sizes', JSON.stringify(panelSizes));
    } catch {
      // Panel resizing remains available when browser storage is disabled.
    }
  }, [panelSizes]);

  useEffect(() => {
    if (!booted) return;
    const timeout = window.setTimeout(persistCurrentDraft, 250);
    return () => window.clearTimeout(timeout);
  }, [booted, nodes, edges, timeline, scene, currentProject, dirty, projectName, persistCurrentDraft]);

  useEffect(() => {
    const flushDraft = () => persistCurrentDraft();
    window.addEventListener('pagehide', flushDraft);
    return () => window.removeEventListener('pagehide', flushDraft);
  }, [persistCurrentDraft]);

  useEffect(() => {
    if (!currentProject?.id) {
      setAssets([]);
      return;
    }
    let active = true;
    void api.assets(currentProject.id).then((nextAssets) => {
      if (!active) return;
      setAssets(nextAssets);
      useStudio.setState((state) => state.project?.id === currentProject.id
        ? { project: { ...state.project, assets: nextAssets } }
        : {});
    }).catch(() => {
      if (active) setAssets(currentProject.assets ?? []);
    });
    return () => { active = false; };
  }, [currentProject?.id]);

  useEffect(() => {
    if (booted || !componentsQuery.data || !projectsQuery.data) return;
    const selectedDraftKey = getActiveDraftKey();
    const selectedDraft = selectedDraftKey ? readWorkspaceDraft(selectedDraftKey) : null;
    if (selectedDraft) {
      const recovery = restoreDraft(selectedDraft);
      if (recovery) setMessage({ kind: 'success', text: recovery });
    } else if (projectsQuery.data.length) {
      const selected = projectsQuery.data.find((project) => projectDraftKey(project.id) === selectedDraftKey);
      const opened = projectFromApi(selected ?? projectsQuery.data[0]);
      activeDraftKeyRef.current = projectDraftKey(opened.id);
      latestDraftProjectRef.current = opened;
      setActiveDraftKey(activeDraftKeyRef.current);
      loadProject(opened);
      setProjectName(opened.name);
    } else {
      const starter = makeStarterGraph(componentsQuery.data);
      const key = newDraftKey(crypto.randomUUID());
      activeDraftKeyRef.current = key;
      latestDraftProjectRef.current = starter;
      setActiveDraftKey(key);
      loadProject(starter);
      useStudio.setState({ project: null, dirty: false });
      setProjectName(starter.name);
    }
    setRecoverableDrafts(listWorkspaceDrafts());
    setBooted(true);
  }, [booted, componentsQuery.data, projectsQuery.data, loadProject, restoreDraft]);

  const activeRenderEntries = useMemo(() => Object.entries(sceneOutputs)
    .filter(([, output]) => output.job?.status === 'queued' || output.job?.status === 'running'), [sceneOutputs]);
  const renderQueries = useStudioQueriesRenders(activeRenderEntries.map(([, output]) => output.job!.id));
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
        if (previous.job?.id === data.id && previous.job.status === data.status && previous.job.stage === data.stage
          && previous.job.updatedAt === data.updatedAt) return previous;
        return { ...previous, job: data };
      });
      if (!['succeeded', 'failed', 'cancelled'].includes(data.status) || handledTerminalJobsRef.current.has(data.id)) return;
      handledTerminalJobsRef.current.add(data.id);
      void api.logs(data.id).then((result) => {
        if (scope === currentOutputKey) setLogs(result.logs);
      }).catch(() => undefined);
      if (identity.projectId === currentProject?.id) void renderHistoryQuery.refetch();
      if (data.status === 'succeeded') {
        void refetchStorage();
        setManimWarm(true);
      }
      if (scope === currentOutputKey) {
        setBusy(null);
        // Show the finished video instead of an older still captured at the same playhead.
        if (data.status === 'succeeded') setPreviewFrame(null);
        if (data.status === 'succeeded') setMessage({ kind: 'success', text: 'Render finished. MP4 artifact verified.' });
        // Only a failure opens the raw render console; a finished MP4 speaks for itself in the preview.
        if (data.status === 'failed') {
          setMessage({ kind: 'error', text: data.message ?? 'Render failed.' });
          setDockTab('Logs');
        }
      }
    });
  }, [renderQueries, activeRenderEntries, updateSceneOutput, currentOutputKey, currentProject?.id, renderHistoryQuery.refetch, refetchStorage]);

  useEffect(() => {
    const video = previewVideoRef.current;
    if (!video || !Number.isFinite(video.duration)) return;
    const targetTime = Math.min(playheadTime, video.duration);
    if (Math.abs(video.currentTime - targetTime) > 0.05) video.currentTime = targetTime;
  }, [job?.id, job?.status, playheadTime]);

  useEffect(() => {
    if (!previewFrame) {
      setPreviewFrameUrl(null);
      return;
    }
    const url = URL.createObjectURL(previewFrame.blob);
    setPreviewFrameUrl(url);
    return () => URL.revokeObjectURL(url);
  }, [previewFrame]);

  const categories = useMemo(() => ['All', ...Array.from(new Set((componentsQuery.data ?? []).map((entry) => entry.category)))], [componentsQuery.data]);
  const subcategories = useMemo(() => ['All', ...Array.from(new Set((componentsQuery.data ?? [])
    .filter((entry) => category === 'All' || entry.category === category)
    .map((entry) => entry.subcategory ?? entry.category)))], [category, componentsQuery.data]);
  const filteredComponents = useMemo(() => (componentsQuery.data ?? []).filter((component) => {
    const matchesCategory = category === 'All' || component.category === category;
    const matchesSubcategory = subcategory === 'All' || (component.subcategory ?? component.category) === subcategory;
    const requiredInputs = component.inputs.filter((port) => port.required).map((port) => port.label).join(' ');
    const haystack = `${component.id} ${component.name} ${component.category} ${component.subcategory ?? ''} ${component.description} ${requiredInputs} ${component.tags.join(' ')}`.toLowerCase();
    return matchesCategory && matchesSubcategory && haystack.includes(search.toLowerCase());
  }), [componentsQuery.data, category, subcategory, search]);
  const selectedNode = nodes.find((node) => node.id === selectedNodeId) ?? null;

  const addById = useCallback((id: string, position?: { x: number; y: number }) => {
    const component = componentsQuery.data?.find((item) => item.id === id);
    if (!component) return;
    const canvas = flowCanvasRef.current?.querySelector<HTMLElement>('.react-flow__pane');
    const nextPosition = position ?? (canvas
      ? screenToFlowPosition(chooseNodeScreenPosition(
          canvas.getBoundingClientRect(),
          Array.from(flowCanvasRef.current?.querySelectorAll<HTMLElement>('.react-flow__node') ?? [])
            .map((node) => node.getBoundingClientRect()),
          flowCanvasRef.current?.querySelector<HTMLElement>('.react-flow__minimap')?.getBoundingClientRect() ?? null,
        ))
      : { x: 24, y: 24 });
    setSelectedNodeId(addNode(component, nextPosition));
  }, [addNode, componentsQuery.data, screenToFlowPosition, setSelectedNodeId]);

  const save = useCallback(async (): Promise<boolean> => {
    setBusy('save');
    setMessage(null);
    let projectPersisted = false;
    const importingAssetCount = pendingImportAssets.length;
    try {
      const state = useStudio.getState();
      const document = toProjectDocument(state, projectName, state.project ?? latestDraftProjectRef.current);
      let saved = state.project
        ? await api.updateProject(document)
        : await api.createProject(document);
      projectPersisted = true;
      markSaved(saved);
      setAssets(saved.assets ?? []);
      setProjectName(saved.name);
      if (pendingImportAssets.length) {
        setAssetUploading(true);
        for (const staged of pendingImportAssets) {
          await api.uploadAsset(saved.id, portableAssetFile(staged));
          setPendingImportAssets((items) => items.filter((item) => item.localId !== staged.localId));
        }
        saved = await api.project(saved.id);
        setAssetUploading(false);
      }
      markSaved(saved);
      setAssets(saved.assets ?? []);
      setProjectName(saved.name);
      const savedDraftKey = projectDraftKey(saved.id);
      if (activeDraftKeyRef.current && activeDraftKeyRef.current !== savedDraftKey) deleteWorkspaceDraft(activeDraftKeyRef.current);
      activeDraftKeyRef.current = savedDraftKey;
      latestDraftProjectRef.current = saved;
      setActiveDraftKey(savedDraftKey);
      deleteWorkspaceDraft(savedDraftKey);
      newDraftsCache();
      await projectsQuery.refetch();
      setMessage({ kind: 'success', text: projectSavedMessage(browserWorkspace(), importingAssetCount) });
      return true;
    } catch (error) {
      if (projectPersisted) void projectsQuery.refetch();
      setMessage({ kind: 'error', text: projectPersisted ? 'Project saved, but some imported assets could not be uploaded. Save again to retry.' : error instanceof Error ? error.message : 'Could not save project.' });
      return false;
    } finally {
      setAssetUploading(false);
      setBusy(null);
    }
  }, [markSaved, newDraftsCache, pendingImportAssets, projectName, projectsQuery]);

  const saveTemplate = useCallback(async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setSavingTemplate(true);
    setMessage(null);
    try {
      const state = useStudio.getState();
      const selectedIds = state.nodes.filter((node) => node.selected).map((node) => node.id);
      const includedIds = new Set(selectedIds.length ? selectedIds : state.selectedNodeId ? [state.selectedNodeId] : state.nodes.map((node) => node.id));
      const document = toProjectDocument(state, projectName);
      const graph = {
        ...document.graph,
        nodes: document.graph.nodes.filter((node) => includedIds.has(node.id)),
        edges: document.graph.edges.filter((edge) => includedIds.has(edge.source) && includedIds.has(edge.target)),
      };
      const saved = await api.createSavedComponent({
        name: templateName,
        description: templateDescription,
        tags: templateTags.split(',').map((tag) => tag.trim()).filter(Boolean),
        graph,
        timeline: document.timeline.filter((item) => includedIds.has(item.nodeId)),
      });
      await savedComponentsQuery.refetch();
      setSaveTemplateOpen(false);
      setMessage({ kind: 'success', text: `Saved “${saved.name}” as a reusable graph. It is now included in component retrieval.` });
    } catch (error) {
      setMessage({ kind: 'error', text: error instanceof Error ? error.message : 'Could not save this reusable graph.' });
    } finally {
      setSavingTemplate(false);
    }
  }, [projectName, savedComponentsQuery, templateDescription, templateName, templateTags]);

  const insertTemplate = useCallback(async (summary: SavedGraphComponentSummary) => {
    try {
      const template = await api.savedComponent(summary.id);
      const nodeId = useStudio.getState().insertGraphTemplate(template.graph, template.timeline);
      if (!nodeId) throw new Error('This saved graph has no nodes to insert.');
      setSelectedNodeId(nodeId);
      setMessage({ kind: 'success', text: `Inserted “${template.name}” into the current scene.` });
    } catch (error) {
      setMessage({ kind: 'error', text: error instanceof Error ? error.message : 'Could not insert this saved graph.' });
    }
  }, [setSelectedNodeId]);

  const removeTemplate = useCallback(async (summary: SavedGraphComponentSummary) => {
    if (!window.confirm(`Delete “${summary.name}” from your saved graph library?`)) return;
    try {
      await api.deleteSavedComponent(summary.id);
      await savedComponentsQuery.refetch();
      setMessage({ kind: 'success', text: `Deleted “${summary.name}” from your saved components.` });
    } catch (error) {
      setMessage({ kind: 'error', text: error instanceof Error ? error.message : 'Could not delete this saved graph.' });
    }
  }, [savedComponentsQuery]);

  const createScene = useCallback(async () => {
    setBusy('save');
    setMessage(null);
    try {
      const state = useStudio.getState();
      const draft = toProjectDocument(state, projectName, state.project ?? latestDraftProjectRef.current);
      const saved = state.project ? await api.updateProject(draft) : await api.createProject(draft);
      await api.createScene(saved.id, `Scene ${(saved.scenes?.length ?? 1) + 1}`);
      const reopened = await api.project(saved.id);
      const savedDraftKey = projectDraftKey(reopened.id);
      if (activeDraftKeyRef.current && activeDraftKeyRef.current !== savedDraftKey) deleteWorkspaceDraft(activeDraftKeyRef.current);
      activeDraftKeyRef.current = savedDraftKey;
      latestDraftProjectRef.current = reopened;
      setActiveDraftKey(activeDraftKeyRef.current);
      deleteWorkspaceDraft(activeDraftKeyRef.current);
      newDraftsCache();
      loadProject(reopened);
      setProjectName(reopened.name);
      await projectsQuery.refetch();
      setMessage({ kind: 'success', text: `Created a scene in ${reopened.name}.` });
    } catch (error) {
      setMessage({ kind: 'error', text: error instanceof Error ? error.message : 'Could not create a scene.' });
    } finally {
      setBusy(null);
    }
  }, [loadProject, newDraftsCache, projectName, projectsQuery]);

  const uploadAsset = useCallback(async (file: File) => {
    const projectId = useStudio.getState().project?.id;
    if (!projectId) {
      setMessage({ kind: 'error', text: 'Save the project before uploading assets.' });
      return;
    }
    setAssetUploading(true);
    try {
      const uploaded = await api.uploadAsset(projectId, file);
      const nextAssets = [...assets, uploaded];
      setAssets(nextAssets);
      useStudio.setState((state) => state.project?.id === projectId
        ? { project: { ...state.project, assets: nextAssets } }
        : {});
      setMessage({ kind: 'success', text: `Uploaded ${uploaded.name}.` });
      void refetchStorage();
    } catch (error) {
      setMessage({ kind: 'error', text: error instanceof Error ? error.message : 'Asset upload failed.' });
    } finally {
      setAssetUploading(false);
    }
  }, [assets, refetchStorage]);

  const deleteAsset = useCallback(async (assetId: string) => {
    const projectId = useStudio.getState().project?.id;
    if (!projectId) return;
    try {
      await api.deleteAsset(projectId, assetId);
      const nextAssets = assets.filter((asset) => asset.id !== assetId);
      setAssets(nextAssets);
      useStudio.setState((state) => state.project?.id === projectId
        ? { project: { ...state.project, assets: nextAssets } }
        : {});
      setMessage({ kind: 'success', text: 'Asset removed from the project.' });
      void refetchStorage();
    } catch (error) {
      setMessage({ kind: 'error', text: error instanceof Error ? error.message : 'Asset deletion failed.' });
    }
  }, [assets, refetchStorage]);

  const renameScene = useCallback(async () => {
    const project = useStudio.getState().project;
    const current = project?.scenes?.find((item) => item.id === project.activeSceneId);
    if (!project?.scenes || !current || busy) return;
    const name = window.prompt('Scene name', current.name)?.trim();
    if (!name || name === current.name) return;
    if (name.length > 160) {
      setMessage({ kind: 'error', text: 'A scene name can have at most 160 characters.' });
      return;
    }
    useStudio.setState({ project: { ...project, scenes: project.scenes.map((item) => item.id === current.id ? { ...item, name } : item) } });
    if (await save()) setMessage({ kind: 'success', text: `Renamed the scene to ${name}.` });
  }, [busy, save]);

  const deleteScene = useCallback(async () => {
    const project = useStudio.getState().project;
    const scenes = project?.scenes ?? [];
    const current = scenes.find((item) => item.id === project?.activeSceneId);
    if (!project || !current || scenes.length < 2 || busy) return;
    if (!window.confirm(`Delete the scene “${current.name}” and its blocks and timeline? This cannot be undone.`)) return;
    persistCurrentDraft();
    // Open another scene first; switching keeps the edits of every scene in the project document.
    selectScene(scenes.find((item) => item.id !== current.id)!.id);
    const switched = useStudio.getState().project!;
    useStudio.setState({ project: { ...switched, scenes: switched.scenes!.filter((item) => item.id !== current.id) } });
    if (await save()) setMessage({ kind: 'success', text: `Deleted the scene ${current.name}.` });
  }, [busy, persistCurrentDraft, save, selectScene]);

  const switchScene = useCallback((sceneId: string) => {
    persistCurrentDraft();
    selectScene(sceneId);
    setBusy(null);
    setMessage({ kind: 'success', text: 'Scene switched. Save the project to persist the selection.' });
  }, [persistCurrentDraft, selectScene]);

  const compile = useCallback(async () => {
    setBusy('compile');
    setMessage(null);
    let requestIdentity: SceneRevisionIdentity | null = null;
    try {
      const state = useStudio.getState();
      const identity = captureSceneIdentity(state, activeDraftKeyRef.current, currentSceneId);
      requestIdentity = identity;
      const result = await api.compile({
        graph: apiGraph(state.nodes, state.edges), timeline: state.timeline, scene: state.scene,
        projectId: identity.projectId, sceneId: identity.sceneId,
      });
      updateSceneOutput(identity, (previous) => ({
        ...previous, compileIssues: result.issues, compiledCode: result.code ?? '',
        sourceMap: result.sourceMap, compiledIdentity: identity,
        mathFindings: result.mathFindings, mathIdentity: identity,
      }));
      if (sameSceneRevision(identity, currentIdentity)) {
        setDockTab('Code');
        if (!result.valid) setMessage({ kind: 'error', text: result.issues.map((issue) => issue.message).join(' · ') });
        else setMessage({ kind: 'success', text: 'Graph validated and compiled to ManimCE Python.' });
      }
    } catch (error) {
      if (!requestIdentity || sameSceneRevision(requestIdentity, currentIdentity)) {
        setMessage({ kind: 'error', text: error instanceof Error ? error.message : 'Could not compile graph.' });
      }
    } finally {
      setBusy(null);
    }
  }, [currentIdentity, currentSceneId, updateSceneOutput]);

  const previewFrameAtPlayhead = useCallback(async (time = playheadTime) => {
    setPreviewMode('manim');
    const requestId = ++previewFrameRequestRef.current;
    const identity = currentIdentity;
    setPlayheadTime(time);
    setPreviewFrameRequest({ time, startedAt: Date.now() });
    setPreviewFrameError(null);
    try {
      const result = await api.previewFrame(currentGraph, timeline, scene, time);
      setManimWarm(true);
      if (requestId !== previewFrameRequestRef.current) return;
      const latestSceneId = sceneIdForDraft(latestDraftProjectRef.current, activeDraftKeyRef.current);
      const latestIdentity = captureSceneIdentity(useStudio.getState(), activeDraftKeyRef.current, latestSceneId);
      if (!sameSceneRevision(identity, latestIdentity)) return;
      setPreviewFrame({ blob: result.blob, time: result.time, durationMs: result.durationMs, identity });
      setPlayheadTime((current) => current === time ? result.time : current);
    } catch (error) {
      const latestSceneId = sceneIdForDraft(latestDraftProjectRef.current, activeDraftKeyRef.current);
      const latestIdentity = captureSceneIdentity(useStudio.getState(), activeDraftKeyRef.current, latestSceneId);
      if (requestId === previewFrameRequestRef.current && sameSceneRevision(identity, latestIdentity)) {
        setPreviewFrameError(error instanceof Error ? error.message : 'Could not render a still frame.');
        if (error instanceof ApiError && error.issues.length) {
          updateSceneOutput(identity, (previous) => ({
            ...previous, compileIssues: error.issues, compiledCode: '', sourceMap: [], compiledIdentity: identity,
          }));
          setDockTab('Code');
        }
      }
    } finally {
      if (requestId === previewFrameRequestRef.current) setPreviewFrameRequest(null);
    }
  }, [currentGraph, currentIdentity, playheadTime, scene, timeline, updateSceneOutput]);

  const focusValidationIssue = useCallback((issue: ValidationIssue) => {
    const target = validationFocusTarget(issue, nodes, edges);
    // A Manim traceback can reference an event while its edit target is the source block.
    const event = issue.code.startsWith('timeline.')
      ? timeline.find((item) => item.id === issue.eventId) ?? timeline.find((item) => item.nodeId === issue.nodeId)
      : undefined;
    if (!target && !event) return;
    setDiagnosticFocus({ identity: currentIdentity, issue: event ? { ...issue, eventId: event.id } : issue });
    if (issue.start != null) setPlayheadTime(issue.start);
    if (issue.code.startsWith('timeline.')) {
      setDockTab('Timeline');
      if (event && issue.start == null) setPlayheadTime(event.start);
    }
    if (!target) return;
    setNodes(nodes.map((node) => {
      const selected = node.id === target.nodeId;
      return Boolean(node.selected) === selected ? node : { ...node, selected };
    }));
    setEdges(edges.map((edge) => {
      const selected = edge.id === target.edgeId;
      return Boolean(edge.selected) === selected ? edge : { ...edge, selected };
    }));
    setSelectedNodeId(target.nodeId);
    const connection = target.edgeId ? edges.find((edge) => edge.id === target.edgeId) : undefined;
    if (connection && getNode(connection.source) && getNode(connection.target)) {
      void fitView({ nodes: [{ id: connection.source }, { id: connection.target }], padding: 0.25, maxZoom: 1, duration: 300 });
      return;
    }
    const node = target.focusNodeId ? getNode(target.focusNodeId) : null;
    if (node) {
      setCenter(node.position.x + (node.measured?.width ?? 160) / 2, node.position.y + (node.measured?.height ?? 90) / 2, { zoom: 1, duration: 300 });
    }
  }, [currentIdentity, edges, fitView, getNode, nodes, setCenter, setEdges, setNodes, setSelectedNodeId, timeline]);

  const focusMathField = useCallback((nodeId: string, parameter: string) => {
    focusValidationIssue({ code: 'math.focus', message: '', nodeId, parameters: [parameter] });
  }, [focusValidationIssue]);

  const jumpToVisualFinding = useCallback((finding: Pick<VisualFinding, 'time' | 'nodeId' | 'message'> & { code: string }) => {
    setPreviewMode('manim');
    setPreviewFrame(null);
    setPlayheadTime(finding.time);
    const video = previewVideoRef.current;
    if (video && Number.isFinite(video.duration)) {
      video.pause();
      video.currentTime = Math.min(finding.time, video.duration);
    }
    if (finding.nodeId && !renderStale) {
      focusValidationIssue({ code: finding.code, message: finding.message, nodeId: finding.nodeId });
    }
  }, [focusValidationIssue, renderStale]);

  /**
   * Render the current scene to MP4. `quality` exports once at another render quality (a final 1080p MP4) without
   * changing the scene's own setting, which drafts keep using. An approved AI lesson is always exported as approved.
   */
  const render = useCallback(async ({ approval, quality }: { approval?: NonNullable<typeof pipelineApproval>; quality?: SceneConfig['quality'] } = {}) => {
    const startedAt = Date.now();
    setBusy('render');
    setMessage(null);
    let requestIdentity: SceneRevisionIdentity | null = null;
    try {
      const state = useStudio.getState();
      const identity = captureSceneIdentity(state, activeDraftKeyRef.current, currentSceneId);
      requestIdentity = identity;
      if (approval && !sameSceneRevision(approval.identity, identity)) {
        setMessage({ kind: 'error', text: 'Review the current scene before exporting the lesson.' });
        return;
      }
      const requestGraph = apiGraph(state.nodes, state.edges);
      const validation = await api.validate(requestGraph, state.timeline);
      updateSceneOutput(identity, (previous) => ({
        ...previous, mathFindings: validation.mathFindings, mathIdentity: identity,
      }));
      if (!validation.valid) {
        updateSceneOutput(identity, (previous) => ({
          ...previous, compileIssues: validation.issues, compiledCode: '',
          sourceMap: [], compiledIdentity: identity,
        }));
        if (sameSceneRevision(identity, currentIdentity)) {
          setDockTab('Code');
          setMessage({ kind: 'error', text: validation.issues.map((issue) => issue.message).join(' · ') });
        }
        return;
      }
      const sceneName = projectScenes.find((item) => item.id === identity.sceneId)?.name ?? latestDraftProjectRef.current?.name ?? projectNameRef.current;
      if (approval && !sameSceneRevision(identity, captureSceneIdentity(useStudio.getState(), activeDraftKeyRef.current, currentSceneId))) return;
      const requestScene = !approval && quality && quality !== state.scene.quality ? { ...state.scene, quality } : state.scene;
      // The job records the revision of what it rendered, so a one-off export at another quality has its own.
      const renderIdentity = requestScene === state.scene ? identity
        : { ...identity, revision: sceneRevision(identity.projectId, identity.sceneId, requestGraph, state.timeline, requestScene) };
      const result = await api.render(approval ? identity.projectId : state.project?.id ?? null,
        requestGraph, state.timeline, requestScene, identity.sceneId, renderIdentity.revision, sceneName, approval?.runId);
      updateSceneOutput(identity, (previous) => ({ ...previous, job: result, renderIdentity }));
      setRenderClock({ jobId: result.id, startedAt });
      // An approved lesson is compiled for a 1080p final export whatever the scene's quality says.
      setExportQualities((current) => ({ ...current, [result.id]: approval ? 'production' : requestScene.quality }));
      // Progress shows in the preview panel; the dock stays where the user left it (a failure opens Logs).
      if (sameSceneRevision(identity, currentIdentity)) setLogs(`Render ${result.status}: ${result.message ?? 'queued'}\n`);
    } catch (error) {
      if (requestIdentity && sameSceneRevision(requestIdentity, currentIdentity)) {
        setMessage({ kind: 'error', text: error instanceof Error ? error.message : 'Could not start render.' });
        if (error instanceof ApiError && error.status === 429 && /storage is full/i.test(error.message)) {
          setDockTab('History');
          void refetchStorage();
        }
      }
    } finally {
      setBusy((current) => current === 'render' ? null : current);
    }
  }, [currentIdentity, currentSceneId, projectScenes, refetchStorage, updateSceneOutput]);

  const cancelRender = useCallback(async () => {
    if (!job || !currentOutput?.renderIdentity) return;
    try {
      const cancelled = await api.cancelRender(job.id);
      updateSceneOutput(currentOutput.renderIdentity, (previous) => ({ ...previous, job: cancelled }));
      if (['succeeded', 'failed', 'cancelled'].includes(cancelled.status)) {
        setMessage({ kind: 'success', text: 'Render cancelled.' });
        void api.logs(cancelled.id).then((result) => setLogs(result.logs)).catch(() => undefined);
      }
    } catch (error) {
      setMessage({ kind: 'error', text: error instanceof Error ? error.message : 'Could not cancel render.' });
    }
  }, [currentOutput?.renderIdentity, job, updateSceneOutput]);

  const selectHistoricalJob = useCallback((selected: RenderJob) => {
    const identity: SceneRevisionIdentity = {
      projectId: selected.projectId ?? currentIdentity.projectId,
      sceneId: selected.sceneId ?? currentSceneId,
      revision: selected.revision ?? '',
    };
    updateSceneOutput(identity, (previous) => ({ ...previous, job: selected, renderIdentity: identity }));
    setPlayheadTime(0);
  }, [currentIdentity.projectId, currentSceneId, updateSceneOutput]);

  const deleteRender = useCallback(async (target: { id: string; label: string; sizeBytes?: number }) => {
    if (!window.confirm(`Delete the render from ${target.label}? Its MP4, manifest and logs are removed. This cannot be undone.`)) return;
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
      await Promise.all([refetchRenderHistory(), refetchStorage()]);
      setMessage({ kind: 'success', text: target.sizeBytes ? `Deleted the render and freed ${formatBytes(target.sizeBytes)}.` : 'Deleted the render.' });
    } catch (error) {
      setMessage({ kind: 'error', text: error instanceof Error ? error.message : 'Could not delete the render.' });
    } finally {
      setDeletingRenderId(null);
    }
  }, [currentOutput?.renderIdentity, currentSceneId, job?.id, refetchRenderHistory, refetchStorage, updateSceneOutput]);

  const showHistoricalLogs = useCallback((selected: RenderJob) => {
    selectHistoricalJob(selected);
    void api.logs(selected.id).then((result) => {
      if (selected.projectId === currentProject?.id || !selected.projectId) setLogs(result.logs);
    });
    setDockTab('Logs');
  }, [currentProject?.id, selectHistoricalJob]);

  const newProject = useCallback(() => {
    persistCurrentDraft();
    const state = useStudio.getState();
    const sample = makeStarterGraph(state.components);
    activeDraftKeyRef.current = newDraftKey(crypto.randomUUID());
    latestDraftProjectRef.current = sample;
    setActiveDraftKey(activeDraftKeyRef.current);
    loadProject(sample);
    useStudio.setState({ project: null, dirty: false });
    setAssets([]);
    setPendingImportAssets([]);
    setProjectName('Untitled Scene');
    setBusy(null);
    setMessage(null);
  }, [loadProject, persistCurrentDraft]);

  const deleteCurrentProject = useCallback(async () => {
    const project = useStudio.getState().project;
    if (!project || busy) return;
    if (!window.confirm(`Delete “${project.name}” from your library? Its scenes and uploaded assets are removed. Its rendered MP4s stay under Storage in the History tab until you delete them. This cannot be undone.`)) return;
    setBusy('save');
    setMessage(null);
    try {
      await api.deleteProject(project.id);
      deleteWorkspaceDraft(projectDraftKey(project.id));
      const starter = makeStarterGraph(useStudio.getState().components);
      activeDraftKeyRef.current = newDraftKey(crypto.randomUUID());
      latestDraftProjectRef.current = starter;
      setActiveDraftKey(activeDraftKeyRef.current);
      loadProject(starter);
      useStudio.setState({ project: null, dirty: false });
      setAssets([]);
      setPendingImportAssets([]);
      setProjectName('Untitled Scene');
      newDraftsCache();
      await projectsQuery.refetch();
      void refetchStorage();
      setMessage({ kind: 'success', text: `Deleted ${project.name}.` });
    } catch (error) {
      setMessage({ kind: 'error', text: error instanceof Error ? error.message : 'Could not delete the project.' });
    } finally {
      setBusy(null);
    }
  }, [busy, loadProject, newDraftsCache, projectsQuery, refetchStorage]);

  const clearSelection = useCallback(() => {
    const state = useStudio.getState();
    if (state.nodes.some((node) => node.selected)) setNodes(state.nodes.map((node) => node.selected ? { ...node, selected: false } : node));
    if (state.edges.some((edge) => edge.selected)) setEdges(state.edges.map((edge) => edge.selected ? { ...edge, selected: false } : edge));
    setSelectedNodeId(null);
  }, [setEdges, setNodes, setSelectedNodeId]);

  const openProject = useCallback((id: string) => {
    persistCurrentDraft();
    if (id.startsWith('draft:')) {
      const key = decodeURIComponent(id.slice('draft:'.length));
      const draft = readWorkspaceDraft(key);
      if (!draft) return;
      const recovery = restoreDraft(draft);
      setAssets(useStudio.getState().project?.assets ?? []);
      setPendingImportAssets([]);
      setBusy(null);
      setMessage({ kind: 'success', text: recovery ?? `Recovered ${draft.projectName}.` });
      return;
    }
    const opened = projectsQuery.data?.find((item) => item.id === id);
    if (!opened) return;
    const key = projectDraftKey(opened.id);
    const draft = readWorkspaceDraft(key);
    const projectToOpen = draft?.project ?? opened;
    activeDraftKeyRef.current = key;
    latestDraftProjectRef.current = projectToOpen;
    setActiveDraftKey(key);
    loadProject(projectToOpen);
    if (draft) useStudio.setState({ dirty: draft.dirty });
    setAssets(projectToOpen.assets ?? []);
    setPendingImportAssets([]);
    setProjectName(projectToOpen.name);
    setBusy(null);
    setMessage({ kind: 'success', text: draft ? `Recovered unsaved changes in ${opened.name}.` : `Opened ${opened.name}.` });
  }, [loadProject, persistCurrentDraft, projectsQuery.data, restoreDraft]);

  const openExample = useCallback(async (exampleId: string) => {
    if (!exampleId || openingExample) return;
    const example = examplesQuery.data?.find((item) => item.id === exampleId);
    if (!example) return;
    setOpeningExample(true);
    setMessage(null);
    let created: ProjectDocument | null = null;
    try {
      persistCurrentDraft();
      const now = new Date().toISOString();
      const editableCopy: ProjectDocument = {
        ...example,
        id: crypto.randomUUID(),
        name: `${example.name} (editable copy)`,
        graph: structuredClone(example.graph),
        timeline: structuredClone(example.timeline),
        scenes: [],
        activeSceneId: null,
        assets: [],
        createdAt: now,
        updatedAt: now,
      };
      created = await api.createProject(editableCopy);
      const opened = projectFromApi(created);
      const key = projectDraftKey(opened.id);
      activeDraftKeyRef.current = key;
      latestDraftProjectRef.current = opened;
      setActiveDraftKey(key);
      loadProject(opened);
      setAssets([]);
      setPendingImportAssets([]);
      setProjectName(opened.name);
      setPlayheadTime(0);
      setPreviewFrame(null);
      setPreviewFrameError(null);
      setDockTab('Timeline');
      const shiftNode = opened.graph.nodes.find((node) => node.componentId === 'animation.shift');
      setParabolaLesson(example.name.toLowerCase().includes('parabola') && shiftNode
        ? { projectId: opened.id, shiftNodeId: shiftNode.id, baselineShiftY: Number(shiftNode.parameters.y ?? 0), step: 'select-shift' }
        : null);
      await projectsQuery.refetch();
      setRecoverableDrafts(listWorkspaceDrafts());
      setMessage({ kind: 'success', text: `Opened an editable copy of ${example.name}.` });
    } catch (error) {
      console.error('Could not open the example', error);
      const reason = error instanceof Error ? error.message : 'Could not open the example.';
      if (created) {
        // The copy exists on the server even though the editor could not switch to it; keep it reachable.
        void projectsQuery.refetch();
        setMessage({ kind: 'error', text: `Created an editable copy of ${example.name} but could not open it: ${reason} Open it from the Open menu.` });
      } else {
        setMessage({ kind: 'error', text: reason });
      }
    } finally {
      setOpeningExample(false);
    }
  }, [examplesQuery.data, loadProject, openingExample, persistCurrentDraft, projectsQuery.refetch]);

  const exportProject = useCallback(async () => {
    try {
      const state = useStudio.getState();
      const projectDocument = toProjectDocument(state, projectName, state.project ?? latestDraftProjectRef.current);
      const embeddedAssets: PortableProjectFile['embeddedAssets'] = pendingImportAssets.map(({ name, mediaType, dataBase64 }) => ({ name, mediaType, dataBase64 }));
      if (currentProject?.id) {
        const savedAssets = await api.assets(currentProject.id);
        projectDocument.assets = savedAssets;
        for (const asset of savedAssets) {
          const blob = await api.downloadAsset(currentProject.id, asset.id);
          embeddedAssets.push({ name: asset.name, mediaType: asset.mediaType, dataBase64: await blobToBase64(blob) });
        }
      }
      const portable: PortableProjectFile = { format: 'manim-studio-project', formatVersion: 1, project: projectDocument, embeddedAssets };
      const link = URL.createObjectURL(new Blob([JSON.stringify(portable, null, 2)], { type: 'application/json' }));
      const anchor = document.createElement('a');
      anchor.href = link;
      anchor.download = `${fileSlug(projectDocument.name)}.json`;
      anchor.click();
      URL.revokeObjectURL(link);
      setMessage({ kind: 'success', text: `Exported the project with ${embeddedAssets.length} embedded asset${embeddedAssets.length === 1 ? '' : 's'}.` });
    } catch (error) {
      setMessage({ kind: 'error', text: error instanceof Error ? error.message : 'Could not export project.' });
    }
  }, [currentProject?.id, pendingImportAssets, projectName]);

  const exportCode = useCallback(() => {
    if (!compiledCode) return;
    const projectDocument = toProjectDocument(useStudio.getState(), projectName);
    const filename = fileSlug(projectDocument.name);
    const link = URL.createObjectURL(new Blob([compiledCode], { type: 'text/x-python' }));
    const anchor = document.createElement('a');
    anchor.href = link;
    anchor.download = `${filename}.py`;
    anchor.click();
    URL.revokeObjectURL(link);
  }, [compiledCode, projectName]);

  const importProject = useCallback(async (event: ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0];
    if (!file) return;
    try {
      let parsed: ProjectDocument | PortableProjectFile;
      try {
        parsed = JSON.parse(await file.text()) as ProjectDocument | PortableProjectFile;
      } catch {
        throw new Error(`${file.name} is not valid JSON, so it cannot be imported as a project.`);
      }
      if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) throw new Error('This file is not a supported Manim Studio 1.0.0 project.');
      let imported: ProjectDocument;
      let embeddedAssets: PortableProjectFile['embeddedAssets'] = [];
      if ('format' in parsed) {
        if (parsed.format !== 'manim-studio-project' || parsed.formatVersion !== 1 || !Array.isArray(parsed.embeddedAssets)) throw new Error('This portable project format is not supported.');
        imported = parsed.project;
        embeddedAssets = parsed.embeddedAssets;
      } else {
        imported = parsed;
      }
      if (imported.schemaVersion !== '1.0.0' || !imported.graph?.nodes || !imported.scene) throw new Error('This file is not a supported Manim Studio 1.0.0 project.');
      const stagedAssets = embeddedAssets.map((asset) => {
        if (!asset || typeof asset.name !== 'string' || typeof asset.mediaType !== 'string' || typeof asset.dataBase64 !== 'string' || !isBase64(asset.dataBase64)) {
          throw new Error('The project contains an invalid embedded asset.');
        }
        return { ...asset, localId: crypto.randomUUID() };
      });
      const hadUnembeddedAssets = !embeddedAssets.length && Boolean(imported.assets?.length);
      persistCurrentDraft();
      imported.assets = [];
      imported.id = crypto.randomUUID();
      imported.createdAt = new Date().toISOString();
      imported.updatedAt = imported.createdAt;
      activeDraftKeyRef.current = newDraftKey(crypto.randomUUID());
      latestDraftProjectRef.current = imported;
      setActiveDraftKey(activeDraftKeyRef.current);
      loadProject(imported);
      useStudio.setState({ project: null, dirty: true });
      setAssets([]);
      setPendingImportAssets(stagedAssets);
      setProjectName(imported.name);
      setMessage({ kind: 'success', text: stagedAssets.length
        ? `Imported project with ${stagedAssets.length} asset${stagedAssets.length === 1 ? '' : 's'}. Save it to add the project and upload its assets.`
        : hadUnembeddedAssets
          ? 'Imported project metadata. This JSON did not include the asset files, so upload them again after saving.'
          : 'Project imported. Save it to add it to your library.' });
    } catch (error) {
      setMessage({ kind: 'error', text: error instanceof Error ? error.message : 'Could not import project.' });
    } finally {
      event.target.value = '';
    }
  }, [loadProject, persistCurrentDraft]);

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
  }, [assistantQuery]);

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
  }, [assistantQuery]);

  const explainNode = useCallback(async (node: StudioNode) => {
    setExplainingNodeId(node.id);
    setNodeExplanation(null);
    try {
      const parametersKey = JSON.stringify(node.data.parameters);
      const value = await api.explainNode(node.data.componentId, node.data.parameters);
      setNodeExplanation({ nodeId: node.id, parametersKey, value });
    } catch (error) {
      setMessage({ kind: 'error', text: error instanceof Error ? error.message : 'Node explanation failed.' });
    } finally {
      setExplainingNodeId(null);
    }
  }, []);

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
  }, [assistantQuery]);

  const stopPendingProposal = useCallback((status: 'cancelled' | 'superseded') => {
    const run = pendingProposal.current;
    if (!run) return;
    pendingProposal.current = null;
    run.controller.abort();
    forgetProposalRun(run.identity, run.id);
    setAssistantGenerating(false);
    setAssistantRepairing(false);
    setMessage({ kind: 'success', text: status === 'cancelled' ? 'Proposal cancelled.' : 'The scene changed. The pending proposal was discarded.' });
    void api.stopProposal(run.id, status).catch(() => undefined);
  }, []);

  useEffect(() => {
    const run = pendingProposal.current;
    if (run && !sameSceneRevision(run.identity, currentIdentity)) stopPendingProposal('superseded');
  }, [currentIdentity, stopPendingProposal]);

  useEffect(() => () => {
    const run = pendingProposal.current;
    if (!run) return;
    pendingProposal.current = null;
    run.controller.abort();
  }, []);

  const { projectId: recoveryProjectId, sceneId: recoverySceneId, revision: editorRevision } = currentIdentity;
  const recoveryRevision = useMemo(() => proposalRecoveryRevision(
    recoveryProjectId, recoverySceneId, currentGraph, timeline, scene,
  ), [recoveryProjectId, recoverySceneId, currentGraph, timeline, scene]);
  useEffect(() => {
    if (!booted || pendingProposal.current) return;
    const identity = { projectId: recoveryProjectId, sceneId: recoverySceneId, revision: editorRevision };
    const recovery = { ...identity, revision: recoveryRevision };
    const id = readProposalRun(recovery);
    if (!id) return;
    const run = { id, identity, controller: new AbortController() };
    pendingProposal.current = run;
    setAssistantGenerating(true);
    setDockTab('AI Search');
    let timer: number | undefined;
    let missing = 0;

    const finish = () => {
      pendingProposal.current = null;
      setAssistantGenerating(false);
    };
    const poll = async () => {
      try {
        let status = await api.pipelineRun(id, run.controller.signal);
        if (pendingProposal.current !== run) return;
        if (status.status === 'superseded' && status.repairRunId) {
          status = await api.pipelineRun(status.repairRunId, run.controller.signal);
          if (pendingProposal.current !== run) return;
        }
        if (status.projectId !== run.identity.projectId || status.sceneId !== run.identity.sceneId) {
          forgetProposalRun(run.identity, id);
          finish();
          return;
        }
        if (status.mode === 'pipeline') setPipelineRun(status);
        if (status.status === 'ready_for_review' && status.proposal) {
          rememberProposalRun(recovery, status.id);
          setProposal({ review: { ...status.proposal, runId: status.id }, identity: run.identity });
          setAssistantResults(status.proposal.retrievedComponents);
          finish();
          return;
        }
        if (isPipelineActive(status.status)) {
          timer = window.setTimeout(() => void poll(), 1000);
          return;
        }
        forgetProposalRun(run.identity, id);
        if (status.status === 'failed' || status.status === 'budget_exhausted') {
          setMessage({ kind: 'error', text: status.status === 'failed'
            ? 'The interrupted proposal failed. You can request a new proposal.'
            : status.failureStatus === 408
              ? 'The interrupted proposal timed out. You can request a new proposal.'
              : 'The interrupted proposal used its budget. You can request a new proposal.' });
        }
        finish();
      } catch (error) {
        if (pendingProposal.current !== run) return;
        if (error instanceof ApiError && error.status === 404 && ++missing < 3) {
          timer = window.setTimeout(() => void poll(), 1000);
          return;
        }
        if (error instanceof ApiError && error.status === 404) forgetProposalRun(run.identity, id);
        else setMessage({ kind: 'error', text: 'Could not reconnect to the proposal. Refresh to try again.' });
        finish();
      }
    };
    void poll();
    return () => window.clearTimeout(timer);
  }, [booted, recoveryProjectId, recoverySceneId, recoveryRevision, editorRevision]);

  const requestProposal = useCallback(async (mode: 'generate' | 'repair', prompt: string, issues: ValidationIssue[]) => {
    if (pendingProposal.current || assistantRepairing || proposalDecision) return;
    persistCurrentDraft();
    const state = useStudio.getState();
    const identity = captureSceneIdentity(state, activeDraftKeyRef.current, currentSceneId);
    const run = { id: crypto.randomUUID(), identity, controller: new AbortController() };
    pendingProposal.current = run;
    const snapshot = proposalScene(state, identity);
    rememberProposalRun({ ...identity, revision: proposalRecoveryRevision(
      identity.projectId, identity.sceneId, snapshot.graph, snapshot.timeline, snapshot.scene,
    ) }, run.id);
    const setPending = mode === 'generate' ? setAssistantGenerating : setAssistantRepairing;
    setPending(true);
    setMessage(null);
    setDockTab('AI Search');
    try {
      const result = await api.proposeGraph(snapshot, mode, prompt, issues, run.id, run.controller.signal);
      if (pendingProposal.current !== run) return;
      const latestSceneId = sceneIdForDraft(latestDraftProjectRef.current, activeDraftKeyRef.current);
      const latest = captureSceneIdentity(useStudio.getState(), activeDraftKeyRef.current, latestSceneId);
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
        setPending(false);
      }
    }
  }, [assistantRepairing, currentSceneId, persistCurrentDraft, proposalDecision, stopPendingProposal]);

  const createAnimation = useCallback(async () => {
    const prompt = assistantQuery.trim();
    if (prompt.length < 5 || pendingProposal.current || assistantRepairing || proposalDecision) return;
    persistCurrentDraft();
    const state = useStudio.getState();
    const identity = captureSceneIdentity(state, activeDraftKeyRef.current, currentSceneId);
    const snapshot = proposalScene(state, identity);
    const recovery = { ...identity, revision: proposalRecoveryRevision(
      identity.projectId, identity.sceneId, snapshot.graph, snapshot.timeline, snapshot.scene) };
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
      rememberProposalRun(recovery, run.id);
      setPipelineRun(run);
      setPipelineWatch({ id: run.id, identity, recovery });
    } catch (error) {
      setAssistantGenerating(false);
      setMessage({ kind: 'error', text: error instanceof Error ? error.message : 'Could not start the animation pipeline.' });
    }
  }, [assistantQuery, assistantRepairing, currentSceneId, persistCurrentDraft, proposalDecision]);

  useEffect(() => {
    if (!pipelineWatch) return;
    const run = { id: pipelineWatch.id, identity: pipelineWatch.identity, controller: new AbortController() };
    pendingProposal.current = run;
    let timer: number | undefined;
    let failures = 0;
    const finish = () => {
      if (pendingProposal.current === run) pendingProposal.current = null;
      setAssistantGenerating(false);
      setPipelineWatch(null);
    };
    const poll = async () => {
      try {
        const status = await api.pipelineRun(run.id, run.controller.signal);
        if (pendingProposal.current !== run) return;
        failures = 0;
        setPipelineRun(status);
        if (status.status === 'ready_for_review' && status.proposal) {
          setProposal({ review: { ...status.proposal, runId: status.id }, identity: run.identity });
          setAssistantResults(status.proposal.retrievedComponents);
          finish();
          return;
        }
        if (isPipelineActive(status.status)) {
          timer = window.setTimeout(() => void poll(), 1000);
          return;
        }
        forgetProposalRun(pipelineWatch.recovery, run.id);
        if (status.status !== 'cancelled' && status.status !== 'superseded') {
          setMessage({ kind: 'error', text: status.pipeline?.error ?? (status.status === 'budget_exhausted'
            ? status.failureStatus === 408 ? 'The animation run timed out before a candidate was ready.' : 'The animation run used its model budget.'
            : 'The animation run stopped before a candidate was ready.') });
        }
        finish();
      } catch (error) {
        if (pendingProposal.current !== run || run.controller.signal.aborted) return;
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
    };
  }, [pipelineWatch]);

  const cancelPipeline = useCallback(() => {
    stopPendingProposal('cancelled');
    setPipelineWatch(null);
    setPipelineRun((current) => current ? { ...current, status: 'cancelled' } : current);
  }, [stopPendingProposal]);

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
  }, [currentGraph, currentIdentity, scene, timeline]);

  const generateGraph = useCallback(() => {
    if (assistantQuery.trim()) return requestProposal('generate', assistantQuery, []);
  }, [assistantQuery, requestProposal]);

  const repairGraph = useCallback(() => {
    if (compileIssues.length) return requestProposal('repair',
      assistantQuery.trim() || 'Repair the current graph while preserving its intended animation.', compileIssues);
  }, [assistantQuery, compileIssues, requestProposal]);

  const canRepairVisualFinding = (finding: VisualFinding) => {
    // A repair edits the scene that was rendered, so an export at the other render quality cannot be repaired.
    if (renderStale || !job?.revision || job.revision !== currentIdentity.revision || !finding.boundsPx) return false;
    if (finding.code === 'visual.object_framing') return finding.evidence === 'native_layout';
    if (finding.evidence !== 'native_bounds' && finding.evidence !== 'pixels_and_native_label') return false;
    if (finding.code === 'visual.label_low_contrast' && !finding.backdropColor) return false;
    return nodes.some((node) => node.id === finding.nodeId
      && ['typography.text', 'typography.formula', 'typography.math_terms'].includes(node.data.componentId));
  };

  const repairVisualFinding = useCallback(async (index: number) => {
    if (!job?.revision || renderStale || assistantRepairing || pendingProposal.current || proposalDecision) return;
    const state = useStudio.getState();
    const identity = captureSceneIdentity(state, activeDraftKeyRef.current, currentSceneId);
    if (identity.revision !== job.revision) return;
    setAssistantRepairing(true);
    setMessage(null);
    try {
      const result = await api.proposeVisualRepair(job.id, proposalScene(state, identity), identity.revision, index);
      setProposal({ review: result, identity });
      setDockTab('AI Search');
    } catch (error) {
      setMessage({ kind: 'error', text: error instanceof Error ? error.message : 'Could not propose a visual repair.' });
    } finally {
      setAssistantRepairing(false);
    }
  }, [assistantRepairing, currentSceneId, job, proposalDecision, renderStale]);

  const applyProposal = useCallback(async (commit = false, candidateJobId?: string) => {
    if (!proposal || proposalDecision || pendingProposal.current || assistantRepairing) return;
    const state = useStudio.getState();
    const identity = captureSceneIdentity(state, activeDraftKeyRef.current, currentSceneId);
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
      const current = captureSceneIdentity(useStudio.getState(), activeDraftKeyRef.current, currentSceneId);
      if (!sameSceneRevision(identity, current)) {
        setMessage({ kind: saved ? 'success' : 'error', text: saved
          ? 'The revision was saved. Your newer edits are still in the editor.'
          : 'The scene changed while applying the proposal. Request a new proposal.' });
        return;
      }
      useStudio.getState().applyGeneratedGraph(result.graph, result.timeline, result.scene);
      if (saved) markSaved(saved.project);
      setMessage({ kind: 'success', text: saved ? 'Applied and saved the revision.' : 'Applied the proposed edits.' });
      if (pipelineRun && proposal.review.runId === pipelineRun.id) {
        const applied = captureSceneIdentity(useStudio.getState(), activeDraftKeyRef.current, currentSceneId);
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
  }, [assistantRepairing, currentSceneId, markSaved, pipelineRun, proposal, proposalDecision]);

  const repairProposalCandidate = useCallback(async (index: number) => {
    const runId = proposal?.review.runId;
    if (!proposal || !runId || assistantRepairing || proposalDecision || pendingProposal.current) return;
    const state = useStudio.getState();
    const identity = captureSceneIdentity(state, activeDraftKeyRef.current, currentSceneId);
    if (!sameSceneRevision(proposal.identity, identity)) return;
    setAssistantRepairing(true);
    setMessage(null);
    try {
      const review = await api.repairProposalCandidate(runId, proposalScene(state, identity), proposal.review.ir_digest, index);
      if (review.runId) rememberProposalRun({ ...identity, revision: recoveryRevision }, review.runId);
      setProposal((current) => current === proposal ? { review, identity } : current);
    } catch (error) {
      setMessage({ kind: 'error', text: error instanceof Error ? error.message : 'Could not repair the candidate.' });
    } finally {
      setAssistantRepairing(false);
    }
  }, [assistantRepairing, currentSceneId, proposal, proposalDecision, recoveryRevision]);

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
  }, [proposal, proposalDecision]);

  const addTimelineEvent = useCallback((nodeId: string) => {
    const end = timeline.reduce((value, event) => Math.max(value, event.start + event.duration), 0);
    setTimeline([...timeline, { id: crypto.randomUUID(), nodeId, start: end, duration: 1, easing: 'linear' }]);
  }, [setTimeline, timeline]);

  const deleteTimelineEvent = useCallback((eventId: string) => setTimeline(timeline.filter((event) => event.id !== eventId)), [setTimeline, timeline]);

  useEffect(() => {
    const listener = (event: KeyboardEvent) => {
      if (event.target instanceof Element && event.target.closest('dialog[open], [role="dialog"]')) return;
      // While an example opens, the project being replaced must not be edited, saved or compiled.
      if (openingExample) return;
      if (event.key === '/' && !event.ctrlKey && !event.metaKey && !event.altKey
        && !(event.target instanceof Element && event.target.closest('input, textarea, select, [contenteditable="true"]'))) {
        event.preventDefault();
        librarySearchRef.current?.focus();
        return;
      }
      const action = getEditorShortcut(event);
      if (action === 'undo') {
        event.preventDefault();
        useStudio.getState().undo();
      } else if (action === 'redo') {
        event.preventDefault();
        useStudio.getState().redo();
      } else if (action === 'copy') {
        const state = useStudio.getState();
        const selected = state.nodes.filter((node) => node.selected).map((node) => node.id);
        const ids = selected.length ? selected : state.selectedNodeId ? [state.selectedNodeId] : [];
        if (ids.length) {
          event.preventDefault();
          state.copyNodes(ids);
        }
      } else if (action === 'paste' && useStudio.getState().clipboard?.nodes.length) {
        event.preventDefault();
        useStudio.getState().pasteNodes();
      } else if (action === 'duplicate') {
        const state = useStudio.getState();
        const selected = state.nodes.filter((node) => node.selected).map((node) => node.id);
        const ids = selected.length ? selected : state.selectedNodeId ? [state.selectedNodeId] : [];
        if (ids.length) {
          event.preventDefault();
          state.duplicateNodes(ids);
        }
      } else if (action === 'save') {
        event.preventDefault();
        void save();
      } else if (action === 'compile') {
        event.preventDefault();
        void compile();
      }
    };
    window.addEventListener('keydown', listener);
    return () => window.removeEventListener('keydown', listener);
  }, [compile, openingExample, save]);

  // Check failures first: the workspace never boots without components and projects.
  if (componentsQuery.isError || projectsQuery.isError) {
    return <div className="loading-screen error-screen" role="alert"><AlertCircle /> API connection failed. Start the FastAPI service, then retry.
      <button className="button button-outline compact" onClick={() => { void componentsQuery.refetch(); void projectsQuery.refetch(); }}>Retry</button></div>;
  }
  if (componentsQuery.isLoading || projectsQuery.isLoading || !booted) {
    return <div className="loading-screen"><div className="brand-mark"><Shapes size={20} /></div><LoaderCircle className="spin" size={18} /> Preparing Manim Studio workspace…</div>;
  }
  const saveLabel = !currentProject ? 'Not saved' : dirty ? 'Unsaved' : 'Saved';
  const projectsWithDrafts = new Set(recoverableDrafts.filter((item) => item.projectId && item.dirty && item.key !== activeDraftKeyRef.current).map((item) => item.projectId));
  const savedProjectIds = new Set((projectsQuery.data ?? []).map((item) => item.id));
  // What Render exports now, and the one-off final export offered while the scene stays at the 480p draft preset.
  const sceneExport = exportFormat(scene);
  const finalExport = exportFormat({ ...scene, quality: 'production' });
  const canExportFinal = scene.quality === 'preview' && !(scene.pixelWidth && scene.pixelHeight);
  // With a private renderer, rendering and still frames wait for it; editing, saving and Fast geometry never do.
  const renderer = rendererQuery.data;
  const remoteRenderer = renderer?.mode === 'remote' ? renderer : null;
  const renderUnavailable = remoteRenderer && !remoteRenderer.available
    ? remoteRenderer.detail ?? 'Your renderer is unavailable.' : null;
  const renderBlocked = busy === 'render' || renderActive || renderUnavailable !== null;
  const qualityOf = (jobId: string): SceneConfig['quality'] | undefined => {
    // This tab knows what it asked for; after a reload the stored-render record has the quality the job used.
    const quality = exportQualities[jobId] ?? storageQuery.data?.renders.find((item) => item.id === jobId)?.quality;
    return quality === 'preview' || quality === 'production' ? quality : undefined;
  };
  const jobQuality = job ? qualityOf(job.id) : undefined;
  const jobExport = jobQuality ? exportFormat({ ...scene, quality: jobQuality }) : null;
  const warmUpNote = 'The first render warms up ManimCE and can take a minute or two. Later renders are faster.';
  const previewFrameNote = !manimWarm ? warmUpNote
    : (previewFrameElapsed ?? 0) >= 20 ? 'Still rendering. Longer scenes take more time.' : null;
  const finalExportButton = <button className="button button-outline compact" onClick={() => void render({ quality: 'production' })} disabled={renderBlocked}
    title={renderUnavailable ?? `Export once at ${finalExport.detail}. Render quality stays at ${sceneExport.label} for drafts.`}>Final MP4 · {finalExport.label}</button>;
  const lessonExportActions = <div className="lesson-actions"><button className="button button-render compact" onClick={() => void render()} disabled={renderBlocked}>
    {busy === 'render' ? 'Starting render' : `Render MP4 · ${sceneExport.label}`}</button>{canExportFinal && finalExportButton}</div>;

  return (
    <div className="studio-shell">
      <header className="topbar">
        <div className="brand-lockup">
          <div className="brand-mark"><Shapes size={18} strokeWidth={2.2} /></div>
          <div className="brand-name">manim<span>studio</span><small>EARLY ACCESS</small></div>
        </div>
        <div className="project-bar">
          <div className="project-crumb">WORKSPACE <span>/</span></div>
          <input aria-label="Project name" className="project-name" value={projectName} readOnly={openingExample} onChange={(event) => { setProjectName(event.target.value); useStudio.setState({ dirty: true }); }} />
          {projectScenes.length > 0 && <div className="open-control scene-control"><select aria-label="Active scene" value={activeSceneId} disabled={openingExample} onChange={(event) => switchScene(event.target.value)}>{projectScenes.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}</select><ChevronDown size={12} /></div>}
          {projectScenes.length > 0 && <div className="scene-actions"><button className="icon-button" onClick={() => void renameScene()} disabled={busy !== null || openingExample} aria-label="Rename scene" title="Rename this scene"><Pencil size={12} /></button><button className="icon-button" onClick={() => void deleteScene()} disabled={busy !== null || openingExample || projectScenes.length < 2} aria-label="Delete scene" title={projectScenes.length < 2 ? 'A project needs at least one scene' : 'Delete this scene'}><X size={13} /></button></div>}
          <span className={`save-state ${saveLabel === 'Saved' ? '' : 'unsaved'}`} title={currentProject ? undefined : 'This project is not in your library yet. Save to keep it.'}><span />{saveLabel}</span>
          {currentProject && <button className="icon-button" onClick={() => void deleteCurrentProject()} disabled={busy !== null || openingExample} aria-label="Delete project" title="Delete project from your library"><Trash2 size={13} /></button>}
        </div>
        <div className="top-actions">
          {remoteRenderer
            ? <div className={`engine-status ${remoteRenderer.available ? 'online' : 'offline'}`} role="status" aria-label="Renderer status"
                title={remoteRenderer.available ? `Renders on ${remoteRenderer.name} (ManimCE ${remoteRenderer.manimCE}, ${remoteRenderer.sandbox === 'container' ? 'sandboxed' : 'unsandboxed'})` : renderUnavailable ?? undefined}>
                <span className="status-dot" />{remoteRenderer.available ? 'Renderer online' : remoteRenderer.configured ? 'Renderer offline' : 'No renderer'}
              </div>
            : <div className={`engine-status ${healthQuery.data?.manimCE ? 'online' : 'offline'}`} title={healthQuery.data?.manimCE ? `ManimCE ${healthQuery.data.manimCE}` : 'ManimCE not detected'}>
                <span className="status-dot" />{healthQuery.data?.manimCE ? 'ManimCE ready' : 'Manim unavailable'}
              </div>}
          <button className="button button-quiet compact" onClick={newProject} title="New project" aria-label="New project" disabled={openingExample}><FilePlus2 size={15} /><span className="top-action-label secondary">New</span></button>
          <button className="button button-quiet compact" onClick={() => void createScene()} title="Create scene" aria-label="Create scene" disabled={busy === 'save' || openingExample}><Plus size={15} /><span className="top-action-label secondary">Scene</span></button>
          <div className="open-control example-control"><Shapes size={14} /><select aria-label="Load example" value="" disabled={openingExample || !examplesQuery.data?.length} onChange={(event) => void openExample(event.target.value)}><option value="">{openingExample ? 'Opening' : 'Examples'}</option>{(examplesQuery.data ?? []).map((example) => <option key={example.id} value={example.id}>{example.name}</option>)}</select><ChevronDown size={12} /></div>
          <div className="open-control"><FolderOpen size={15} /><select aria-label="Open project" value="" disabled={openingExample} onChange={(event) => openProject(event.target.value)}><option value="">Open</option>{(projectsQuery.data ?? []).map((item) => <option key={item.id} value={item.id}>{item.name}{projectsWithDrafts.has(item.id) ? ' · unsaved changes' : ''}</option>)}{recoverableDrafts.filter((item) => item.key !== activeDraftKeyRef.current && !(item.projectId && savedProjectIds.has(item.projectId))).map((item) => <option key={item.key} value={`draft:${encodeURIComponent(item.key)}`}>Recover: {item.projectName}</option>)}</select><ChevronDown size={12} /></div>
          <button className="button button-quiet compact" onClick={exportProject} aria-label="Export project"><ArrowDownToLine size={15} /><span className="top-action-label secondary">Export</span></button>
          <button className="button button-outline compact" onClick={() => importRef.current?.click()} aria-label="Import project" disabled={openingExample}><ArrowUpFromLine size={15} /><span className="top-action-label secondary">Import</span></button>
          <input ref={importRef} type="file" accept="application/json,.json" hidden onChange={(event) => void importProject(event)} />
          <button className="button button-save compact" onClick={() => void save()} aria-label={busy === 'save' ? 'Saving project' : 'Save project'} disabled={busy === 'save' || openingExample}><Save size={15} /><span className="top-action-label">{busy === 'save' ? 'Saving' : 'Save'}</span></button>
          {sessionControl}
          <span className="top-separator" />
          <button className="button button-compile compact" onClick={() => void compile()} aria-label={busy === 'compile' ? 'Compiling scene' : 'Compile scene'} disabled={busy === 'compile' || openingExample}><Code2 size={15} /><span className="top-action-label">{busy === 'compile' ? 'Compiling' : 'Compile'}</span></button>
          <button className="button button-render compact" onClick={() => void render()} aria-label={busy === 'render' ? 'Starting render' : 'Render scene'} disabled={busy === 'render' || openingExample || job?.status === 'queued' || job?.status === 'running' || renderUnavailable !== null}
            title={renderUnavailable ?? `Render an MP4 at ${sceneExport.label} (${sceneExport.detail}). Change it with Render quality under the preview.`}><Play size={14} fill="currentColor" /><span className="top-action-label">{busy === 'render' ? 'Starting' : renderActive ? 'Rendering' : 'Render'}</span><span className="render-quality-tag">{sceneExport.label}</span></button>
        </div>
      </header>

      {message && <div className={`toast toast-${message.kind}`}><span>{message.kind === 'success' ? <Check size={15} /> : <AlertCircle size={15} />}{message.text}</span><button onClick={() => setMessage(null)} aria-label="Dismiss"><X size={14} /></button></div>}

      <main className="workspace-grid" inert={openingExample} aria-busy={openingExample} style={{ '--library-panel-width': `${panelSizes.library}px`, '--inspector-panel-width': `${panelSizes.inspector}px` } as CSSProperties}>
        <aside className="library-panel panel">
          <div className="panel-heading"><div><span className="eyebrow">BUILD</span><h2>Components</h2></div><div className="library-heading-actions"><button className="icon-button" aria-label="Save graph as reusable component" title="Save selected nodes as a reusable graph, or save the whole scene when none are selected" disabled={!nodes.length} onClick={() => { setTemplateName(`${projectName} graph`); setTemplateDescription(`Reusable graph saved from ${projectName}.`); setTemplateTags(''); setSaveTemplateOpen(true); }}><Save size={15} /></button><button className="icon-button" aria-label="Component help" title="How to build a scene" aria-expanded={libraryHelpOpen} aria-controls="library-help" onClick={() => setLibraryHelpOpen((open) => !open)}><CircleHelp size={16} /></button></div></div>
          {libraryHelpOpen && <div id="library-help" className="library-help" role="note" aria-label="How to build a scene">
            <ul>
              <li><strong>Add</strong> a block by clicking it, or drag it onto the canvas.</li>
              <li><strong>Connect</strong> blocks by dragging from an output dot to an input. Drop a wire on empty canvas to pick a block that fits.</li>
              <li><strong>Show</strong> an object in the video with an animation such as Create, Write or Fade In; the Timeline sets when each one runs.</li>
              <li>Press <kbd>/</kbd> to search and <kbd>{IS_MAC ? '⌘' : 'Ctrl'}</kbd>+<kbd>↵</kbd> to compile.</li>
            </ul>
          </div>}
          <label className="search-field"><Search size={15} /><input ref={librarySearchRef} value={search} onChange={(event) => setSearch(event.target.value)} onKeyDown={(event) => { if (event.key === 'Escape') { setSearch(''); event.currentTarget.blur(); } }} placeholder="Find a block or lesson…" /><kbd title="Press / to search">/</kbd></label>
          <div className="category-filter" role="tablist" aria-label="Component categories">
            {categories.map((item) => <button key={item} role="tab" aria-selected={category === item} className={category === item ? 'active' : ''} onClick={() => { setCategory(item); setSubcategory('All'); }}>{item}</button>)}
          </div>
          <div className="category-filter subcategory-filter" role="tablist" aria-label="Component subcategories">
            {subcategories.map((item) => <button key={item} role="tab" aria-selected={subcategory === item} className={subcategory === item ? 'active' : ''} onClick={() => setSubcategory(item)}>{item}</button>)}
          </div>
          <div className="library-list">
            {filteredComponents.map((component) => <LibraryItem key={component.id} component={component} onAdd={() => addById(component.id)} />)}
            {!filteredComponents.length && <div className="empty-list">No components match “{search}”.</div>}
          </div>
          <section className="saved-graphs-section" aria-label="Your saved graph components">
            <div className="saved-graphs-heading"><span>YOUR SAVED GRAPHS</span><small>{savedComponentsQuery.data?.length ?? 0}</small></div>
            <div className="saved-graphs-list">
              {savedComponentsQuery.isLoading && <div className="saved-graphs-empty">Loading saved graphs…</div>}
              {savedComponentsQuery.isError && <div className="saved-graphs-empty">Saved graphs unavailable.</div>}
              {(savedComponentsQuery.data ?? []).map((item) => <div className="saved-graph-row" key={item.id}>
                <button className="saved-graph-insert" title={`Insert ${item.name}`} onClick={() => void insertTemplate(item)}>
                  <span><strong>{item.name}</strong><small>{item.componentIds.length} block types · {item.tags.slice(0, 2).join(', ') || 'no tags'}</small></span><Plus size={13} />
                </button>
                <button className="saved-graph-delete" aria-label={`Delete ${item.name}`} title={`Delete ${item.name}`} onClick={() => void removeTemplate(item)}><X size={12} /></button>
              </div>)}
              {!savedComponentsQuery.isLoading && !savedComponentsQuery.isError && !savedComponentsQuery.data?.length && <div className="saved-graphs-empty">Save a graph to reuse it here and include it in retrieval.</div>}
            </div>
          </section>
          <div className="library-footer"><span><span className="live-dot" /> {componentsQuery.data?.length ?? 0} registered blocks</span></div>
        </aside>

        <PanelResizeHandle side="library" value={panelSizes.library} onResize={resizePanelTo} />

        <section className="canvas-panel panel">
          <div className="canvas-toolbar">
            <div className="canvas-location"><span className="canvas-icon"><Shapes size={15} /></span><div><strong>Scene graph</strong><small>{nodes.length} nodes <span>·</span> {edges.length} connections</small></div></div>
          <div className="canvas-tools"><button className="icon-button" aria-label="Undo" title="Undo · Ctrl+Z" disabled={!canUndo} onClick={() => useStudio.getState().undo()}><Undo2 size={14} /></button><button className="icon-button" aria-label="Redo" title="Redo · Ctrl+Shift+Z" disabled={!canRedo} onClick={() => useStudio.getState().redo()}><Redo2 size={14} /></button><button className="icon-button" aria-label="Copy selected nodes" title="Copy · Ctrl+C" onClick={() => { const state = useStudio.getState(); const selected = state.nodes.filter((node) => node.selected).map((node) => node.id); state.copyNodes(selected.length ? selected : state.selectedNodeId ? [state.selectedNodeId] : []); }}><Copy size={13} /></button><button className="icon-button" aria-label="Paste nodes" title="Paste · Ctrl+V" disabled={!canPaste} onClick={() => useStudio.getState().pasteNodes()}><ClipboardPaste size={14} /></button><span className="hint-chip"><span className="keycap">SPACE</span> pan</span><span className="hint-chip"><span className="keycap">{IS_MAC ? '⌘' : 'Ctrl'}</span> + <span className="keycap">↵</span> compile</span><button className="icon-button" aria-label="Clear selection" title="Clear selection" onClick={clearSelection}><X size={15} /></button></div>
          </div>
          <GraphCanvas components={componentsQuery.data ?? []} onSelect={setSelectedNodeId} onRemove={removeNodes} canvasRef={flowCanvasRef} />
          <div className="canvas-statusbar"><span><span className="live-dot" /> Graph ready</span><span className="statusbar-right"><Activity size={12} /> {nodes.length} nodes <i /> {edges.length} edges <i /> React Flow</span></div>
        </section>

        <PanelResizeHandle side="inspector" value={panelSizes.inspector} onResize={resizePanelTo} />

        <aside className="inspector-panel">
          <section className={`preview-panel panel ${activeParabolaLesson ? 'with-lesson' : ''}`}>
            <div className="panel-heading compact-heading"><div><span className="eyebrow">OUTPUT</span><h2>Scene preview</h2></div><span className="preview-quality"><span className="live-dot" /> {previewMode === 'approximate' ? 'Approximate' : scene.quality === 'preview' ? '480p preview' : '1080p export'}</span></div>
            <div className={`preview-stage ${previewFrameCurrent || job?.status === 'succeeded' ? 'has-video' : ''}`}>
              {previewMode === 'approximate'
                ? <ApproximatePreview graph={currentGraph} timeline={timeline} scene={scene} time={playheadTime}
                    revision={currentIdentity.revision} selectedNodeId={selectedNodeId}
                    nodeNames={new Map(nodes.map((node) => [node.id, node.data.name]))}
                    onSelect={(nodeId) => focusValidationIssue({ code: 'preview.framing', message: '', nodeId })} />
                : previewFrameCurrent && previewFrameUrl
                ? <img className="preview-still" src={previewFrameUrl} alt={`Manim still frame at ${previewFrame?.time.toFixed(2)} seconds`} />
                : job?.status === 'succeeded' && job.artifactUrl
                ? <video key={job.id} ref={previewVideoRef} controls playsInline src={job.artifactUrl}
                    onTimeUpdate={(event) => setPlayheadTime(event.currentTarget.currentTime)}
                    onLoadedMetadata={(event) => { event.currentTarget.currentTime = Math.min(playheadTime, event.currentTarget.duration); }} />
                : <div className="preview-empty">
                    <div className="preview-graphic"><div className="orbit orbit-a" /><div className="orbit orbit-b" /><div className="preview-circle" /><span className="preview-cross">+</span></div>
                    {!renderActive && <><strong>{job ? renderStageLabel(job) : 'Your scene, in motion'}</strong>
                      <span>{job?.message ?? 'Compile or render to see the real ManimCE output.'}</span></>}
                    {job?.status === 'failed' && <button className="button button-quiet compact" onClick={() => setDockTab('Logs')}>View render logs</button>}
                  </div>}
            </div>
            {job && renderActive && <div className="preview-progress" role="status" aria-label="Render progress">
              <LoaderCircle size={13} className="spin" aria-hidden="true" />
              <span>{renderStageLabel(job)}{jobExport ? ` · ${jobExport.label}` : ''}</span>
              {renderElapsed != null && <span className="progress-elapsed" role="timer">{formatElapsed(renderElapsed)}</span>}
              {job.status === 'queued' && job.message && <small>{job.message}</small>}
              {(job.attempt ?? 0) > 1 && <small>Attempt {job.attempt}</small>}
              {!manimWarm && <small className="progress-note">{warmUpNote}</small>}
            </div>}
            {renderUnavailable && !renderActive && <div className="renderer-unavailable" role="status" aria-label="Rendering unavailable">
              <strong>Rendering is unavailable</strong><span>{renderUnavailable}</span>
              {previewMode !== 'approximate' && <button className="text-button" onClick={() => setPreviewMode('approximate')}><Shapes size={13} /> Use Fast geometry</button>}
            </div>}
            {previewFrameRequest && <div className="preview-progress" role="status" aria-label="Frame preview progress">
              <LoaderCircle size={13} className="spin" aria-hidden="true" />
              <span>Rendering frame at {previewFrameRequest.time.toFixed(2)}s</span>
              <span className="progress-elapsed" role="timer">{formatElapsed(previewFrameElapsed ?? 0)}</span>
              {previewFrameNote && <small className="progress-note">{previewFrameNote}</small>}
            </div>}
            <div className="preview-controls"><select aria-label="Preview mode" value={previewMode}
              onChange={(event) => setPreviewMode(event.target.value as 'manim' | 'approximate')}>
              <option value="manim">Manim output</option><option value="approximate">Fast geometry</option>
            </select><span><Video size={13} />{previewMode === 'approximate' ? 'Approximate' : 'ManimCE · Cairo'}{previewMode === 'manim' && previewFrameCurrent && previewFrame ? ` · ${previewFrame.time.toFixed(2)}s · ${(previewFrame.durationMs / 1000).toFixed(2)}s` : ''}</span><div><button className="text-button" onClick={() => void previewFrameAtPlayhead()} disabled={previewFrameLoading || renderUnavailable !== null} title={renderUnavailable ?? 'Render a ManimCE still frame at the playhead'}>{previewFrameLoading ? <LoaderCircle size={13} className="spin" /> : <Gauge size={13} />}{previewFrameLoading ? 'Rendering frame' : 'Preview frame'}</button><button className="text-button" onClick={() => void checkLayout()} disabled={twinChecking} title="Simulate the scene without Manim and check framing, overlaps and empty frames">{twinChecking ? <LoaderCircle size={13} className="spin" /> : <Shapes size={13} />}{twinChecking ? 'Checking' : 'Check layout'}</button>{job && renderStale && <span className="stale-output-label">STALE OUTPUT</span>}{job?.status === 'succeeded' && job.artifactUrl && <a className="text-button" href={job.artifactUrl} download={`manim-studio-${job.id}.mp4`}><ArrowDownToLine size={13} /> Download MP4{jobExport ? ` · ${jobExport.label}` : ''}</a>}{job?.manifestUrl && <a className="text-button" href={job.manifestUrl} target="_blank" rel="noreferrer">Manifest</a>}{job?.manifestUrl && job.visualStatus && <VisualChecks key={job.id} job={job} onJump={jumpToVisualFinding} canRepair={canRepairVisualFinding} onRepair={(index) => void repairVisualFinding(index)} repairing={assistantRepairing} />}<select aria-label="Render quality" value={scene.quality} onChange={(event) => setScene({ ...scene, quality: event.target.value as SceneConfig['quality'] })}><option value="preview">Preview · 480p</option><option value="production">Production · 1080p</option></select>{(job?.status === 'queued' || job?.status === 'running') && <button className="text-button danger-text" onClick={() => void cancelRender()}>Cancel</button>}</div>{previewFrameError && <span className="preview-frame-error" role="alert">{previewFrameError}</span>}</div>
            {twinCheck && sameSceneRevision(twinCheck.identity, currentIdentity) && <TwinSummary report={twinCheck.report} onDismiss={() => setTwinCheck(null)}
              onFocusNode={(nodeId, text) => focusValidationIssue({ code: 'twin.focus', message: text, nodeId })} />}
            {activeParabolaLesson && <section className="lesson-card" aria-label={`Lesson step ${activeParabolaLesson.step === 'select-shift' || activeParabolaLesson.step === 'change-shift' ? 1 : activeParabolaLesson.step === 'preview' ? 2 : 3} of 3`}>
              <div className="lesson-eyebrow">FIRST LESSON · PARABOLA</div>
              {activeParabolaLesson.step === 'select-shift' && <><strong>1. Change the vertical shift</strong><p>Select the Shift block to edit how far the curve moves up or down.</p><button className="button button-outline compact" onClick={() => focusValidationIssue({ code: 'lesson.focus', message: 'Select the vertical shift block.', nodeId: activeParabolaLesson.shiftNodeId, edgeId: null })}>Select Shift block</button></>}
              {activeParabolaLesson.step === 'change-shift' && <><strong>1. Change the vertical shift</strong><p>In Properties, change the Shift block’s <code>y</code> value. Positive values move the parabola up.</p></>}
              {activeParabolaLesson.step === 'preview' && <><strong>2. Preview your change</strong><p>Capture a still frame at 5 seconds to see the shifted curve.</p><button className="button button-compile compact" onClick={() => void previewFrameAtPlayhead(5)} disabled={previewFrameLoading}>{previewFrameLoading ? `Rendering frame · ${formatElapsed(previewFrameElapsed ?? 0)}` : 'Preview at 5.00s'}</button></>}
              {activeParabolaLesson.step === 'export' && <><strong>3. Export an MP4</strong><p>Render the edited scene, then download the verified MP4 from the preview panel.</p>
                <p>{canExportFinal ? `Draft ${sceneExport.label} (${sceneExport.detail}) is quick to check. Final ${finalExport.label} (${finalExport.detail}) takes longer.` : `Exports at ${sceneExport.label} (${sceneExport.detail}).`}</p>
                {lessonExportActions}</>}
              {activeParabolaLesson.step === 'complete' && <><strong>MP4 ready</strong>
                <p>{renderActive ? `Rendering the ${jobExport ? `${jobExport.label} ` : ''}MP4. Progress shows above.`
                  : job?.status === 'succeeded' ? `Your ${jobExport ? `${jobExport.label} ` : ''}video is ready. Use Download MP4 above to save it.`
                  : 'The last render did not finish. Render the MP4 again to download it.'}</p>
                {!renderActive && job?.status !== 'succeeded' && lessonExportActions}
                {job?.status === 'succeeded' && jobQuality === 'preview' && canExportFinal && <><p>That is the quick {sceneExport.label} draft. Export the final {finalExport.label} video when you are happy with it.</p>{finalExportButton}</>}</>}
            </section>}
          </section>
          <section className="properties-panel panel">
            <div className="panel-heading compact-heading"><div><span className="eyebrow">DETAILS</span><h2>Properties</h2></div>{selectedNode && <span className="selected-badge">Selected</span>}</div>
            {selectedNode
              ? <Inspector node={selectedNode} issue={focusedIssue?.nodeId === selectedNode.id ? focusedIssue : undefined} onAddTimeline={() => addTimelineEvent(selectedNode.id)} canExplain={Boolean(healthQuery.data?.llmConfigured)} explaining={explainingNodeId === selectedNode.id} explanation={nodeExplanation?.nodeId === selectedNode.id && nodeExplanation.parametersKey === JSON.stringify(selectedNode.data.parameters) ? nodeExplanation.value : null} onExplain={() => void explainNode(selectedNode)} />
              : <div className="inspector-empty"><div className="inspector-empty-icon"><Gauge size={17} /></div><strong>Nothing selected</strong><span>Choose a node to edit its parameters and connections.</span></div>}
          </section>
        </aside>
      </main>

      <section className="dock-panel panel" inert={openingExample} aria-busy={openingExample}>
        <div className="dock-tabs">
          <div className="dock-tab-list">{DOCK_TABS.map((tab) => <button key={tab} className={`dock-tab ${dockTab === tab ? 'active' : ''}`} onClick={() => setDockTab(tab)}>{tab === 'Timeline' ? <Clock3 size={14} /> : tab === 'History' ? <HistoryIcon size={14} /> : tab === 'Assets' ? <FilePlus2 size={14} /> : tab === 'Code' ? <Code2 size={14} /> : tab === 'AI Search' ? <Sparkles size={14} /> : <Terminal size={14} />}{tab}{tab === 'Code' && compiledCode && <span className="tab-state-dot" />}</button>)}</div>
          <div className="dock-actions">{dockTab === 'Timeline' && <button className="icon-button" onClick={() => setTimeline([])} title="Clear timeline"><Trash2 size={14} /></button>}{dockTab === 'History' && <button className="text-button" onClick={() => { void renderHistoryQuery.refetch(); void refetchStorage(); }}><HistoryIcon size={13} /> Refresh history</button>}{dockTab === 'Assets' && <span className="retrieval-badge">PROJECT MEDIA</span>}{dockTab === 'Code' && <>{compiledCode && <>{compiledStale && <span className="stale-output-label">STALE CODE</span>}<button className="text-button" onClick={exportCode}><ArrowDownToLine size={13} /> Export Python</button></>}<button className="text-button" onClick={() => void compile()}><Code2 size={13} /> Refresh code</button></>}{dockTab === 'AI Search' && <span className="retrieval-badge">REGISTRY RETRIEVAL</span>}{dockTab === 'Logs' && job && <span className={`job-chip job-${job.status}`}>{job.status}</span>}</div>
        </div>
        <div className="dock-content">
          {dockTab === 'Timeline' && <TimelineEditor nodes={nodes} edges={edges} events={timeline} issue={focusedIssue?.code.startsWith('timeline.') ? focusedIssue : undefined} selectedNodeId={selectedNodeId} playheadTime={playheadTime} onPlayheadChange={setPlayheadTime} onChange={setTimeline} onSelect={setSelectedNodeId} onDelete={deleteTimelineEvent} />}
          {dockTab === 'History' && <div className="history-tab">
            <StoragePanel storage={storageQuery.data} loading={storageQuery.isLoading} failed={storageQuery.isError} deletingJobId={deletingRenderId}
              onDelete={(item: StoredRender) => void deleteRender({ id: item.id, label: storedRenderLabel(item), sizeBytes: item.sizeBytes })} />
            {currentProject && <SceneRevisionHistory projectId={currentProject.id} sceneId={currentSceneId} updatedAt={currentProject.updatedAt} />}
            <RenderHistoryPanel projectId={currentProject?.id ?? null} jobs={renderHistoryQuery.data ?? []} loading={renderHistoryQuery.isLoading} failed={renderHistoryQuery.isError} selectedJobId={job?.id ?? null} deletingJobId={deletingRenderId} onSelect={selectHistoricalJob} onLogs={showHistoricalLogs}
              onDelete={(item) => void deleteRender({ id: item.id, label: new Date(item.createdAt).toLocaleString(), sizeBytes: storageQuery.data?.renders.find((stored) => stored.id === item.id)?.sizeBytes })} />
          </div>}
          {dockTab === 'Assets' && <AssetsPanel projectId={currentProject?.id ?? null} assets={assets} uploading={assetUploading} onUpload={(file) => void uploadAsset(file)} onDelete={(assetId) => void deleteAsset(assetId)} />}
          {dockTab === 'Code' && <CodePanel code={compiledCode} sourceLine={compiledStale ? undefined : currentOutput?.sourceMap?.find((entry) => entry.nodeId === selectedNodeId)?.startLine} issues={compileIssues} findings={mathFindings} repairEnabled={Boolean(healthQuery.data?.llmConfigured)} repairing={assistantRepairing} onCompile={() => void compile()} onRepair={() => void repairGraph()} onIssue={compiledStale ? undefined : focusValidationIssue} onMathField={focusMathField} />}
          {dockTab === 'AI Search' && <>
            {pipelineRun && <PipelineRunPanel run={pipelineRun} onCancel={cancelPipeline}
              onFocusNode={(nodeId, text) => focusValidationIssue({ code: 'pipeline.focus', message: text, nodeId })}
              onRenderFinal={approvedPipeline ? () => void render({ approval: approvedPipeline }) : undefined}
              canRenderFinal={busy !== 'render' && !renderActive} />}
            {proposal && <ProposalReview key={proposal.review.runId ?? proposal.review.ir_digest}
              proposal={proposal.review} baseGraph={currentGraph} baseTimeline={timeline} components={componentsQuery.data ?? []}
              stale={!sameSceneRevision(proposal.identity, currentIdentity)} applying={proposalDecision === 'apply'} rejecting={proposalDecision === 'reject'}
              repairing={assistantRepairing} onApply={(candidateJobId) => void applyProposal(false, candidateJobId)}
              onCommit={currentProject && !dirty ? (candidateJobId) => void applyProposal(true, candidateJobId) : undefined}
              onReject={() => void rejectProposal()} onRepair={(index) => void repairProposalCandidate(index)} />}
            {pendingProposal.current && !pipelineWatch && <button className="button button-quiet compact" onClick={() => stopPendingProposal('cancelled')}>Cancel proposal</button>}
            <SearchPanel query={assistantQuery} setQuery={setAssistantQuery} results={assistantResults} loading={assistantLoading} generating={assistantGenerating || assistantRepairing || Boolean(proposalDecision)} reindexing={assistantReindexing} generationEnabled={Boolean(healthQuery.data?.llmConfigured)} semanticConfigured={Boolean(healthQuery.data?.semanticRetrievalConfigured)} canManageIndex={!browserWorkspace().hosted} onSubmit={runSearch} onSuggest={() => void suggestAnimations()} onGenerate={() => void generateGraph()} onCreate={() => void createAnimation()} modelLabel={healthQuery.data?.llmModel ? `${healthQuery.data.llmModel}${healthQuery.data.reasoningEffort ? ` · ${healthQuery.data.reasoningEffort} reasoning` : ''}${healthQuery.data.llmModelVerified === false ? ' · unverified' : ''}` : null} onReindex={() => void reindexKnowledge()} onRefreshDocs={() => void reindexKnowledge(true)} onAdd={(id) => addById(id)} />
          </>}
          {dockTab === 'Logs' && <LogsPanel text={logs} job={job} findings={renderStale ? undefined : mathFindings} onIssue={renderStale ? undefined : focusValidationIssue} onMathField={focusMathField} onCancel={() => void cancelRender()} />}
        </div>
      </section>

      {openingExample && <div className="workspace-busy" role="status"><LoaderCircle className="spin" size={16} aria-hidden="true" /> Opening example…</div>}
      <footer className="app-footer"><span>MANIM STUDIO <b>0.1.0</b></span><span>{remoteRenderer ? <>{remoteRenderer.available ? `Rendering on ${remoteRenderer.name} · ManimCE ${remoteRenderer.manimCE}` : remoteRenderer.configured ? `Renderer ${remoteRenderer.name} offline` : 'No renderer connected'}</>
        : <>{healthQuery.data?.manimCE ? `ManimCE ${healthQuery.data.manimCE}` : 'ManimCE offline'} <i /> {healthQuery.data?.ffmpeg ? 'FFmpeg ready' : 'FFmpeg missing'} <i /> {healthQuery.data?.latex ? 'LaTeX ready' : 'LaTeX missing'}</>}</span><span>{workspaceLabel(browserWorkspace())}</span></footer>
      {saveTemplateOpen && <div className="dialog-backdrop" onMouseDown={(event) => { if (event.target === event.currentTarget && !savingTemplate) setSaveTemplateOpen(false); }}>
        <form ref={templateDialogRef} className="saved-graph-dialog" role="dialog" aria-modal="true" aria-labelledby="saved-graph-dialog-title" onSubmit={(event) => void saveTemplate(event)}>
          <div className="dialog-eyebrow">REUSABLE COMPONENT</div>
          <h2 id="saved-graph-dialog-title">Save graph to your library</h2>
          <p>Selected nodes will be saved. With no selection, the full scene graph is saved. The graph must pass Studio validation before it is stored.</p>
          <label className="dialog-field"><span>Name</span><input data-autofocus required maxLength={120} value={templateName} onChange={(event) => setTemplateName(event.target.value)} /></label>
          <label className="dialog-field"><span>Description</span><textarea required maxLength={500} rows={3} value={templateDescription} onChange={(event) => setTemplateDescription(event.target.value)} /></label>
          <label className="dialog-field"><span>Tags <small>comma separated</small></span><input maxLength={800} value={templateTags} onChange={(event) => setTemplateTags(event.target.value)} placeholder="geometry, reveal, reusable" /></label>
          <div className="dialog-actions"><button className="button button-quiet compact" type="button" disabled={savingTemplate} onClick={() => setSaveTemplateOpen(false)}>Cancel</button><button className="button button-save compact" type="submit" disabled={savingTemplate}>{savingTemplate ? <LoaderCircle className="spin" size={14} /> : <Save size={14} />}{savingTemplate ? 'Saving' : 'Save graph'}</button></div>
        </form>
      </div>}
    </div>
  );
}

function App({ sessionControl }: { sessionControl?: ReactNode }) {
  return <ReactFlowProvider><StudioWorkspace sessionControl={sessionControl} /></ReactFlowProvider>;
}

export default App;
