import { lazy, Suspense, useCallback, useEffect, useId, useMemo, useRef, useState, type ChangeEvent, type CSSProperties, type DragEvent, type FormEvent, type KeyboardEvent as ReactKeyboardEvent, type PointerEvent } from 'react';
import {
  applyEdgeChanges, applyNodeChanges, Background, BackgroundVariant, Controls,
  MiniMap, ReactFlow, ReactFlowProvider, useReactFlow, type Connection, type EdgeChange,
  type NodeChange,
} from '@xyflow/react';
import {
  Activity, AlertCircle, ArrowDownToLine, ArrowUpFromLine, Check, ChevronDown, CircleHelp,
  ClipboardPaste, Clock3, Code2, Copy, ExternalLink, FilePlus2, FolderOpen, Gauge, History as HistoryIcon, LoaderCircle, Play, Plus,
  Redo2, Save, Search, Shapes, Sparkles, Terminal, Trash2, Undo2, Video, X,
} from 'lucide-react';
import { api, ApiError } from './api';
import { activeDraftKey as getActiveDraftKey, deleteWorkspaceDraft, listWorkspaceDrafts, newDraftKey, projectDraftKey, readWorkspaceDraft, setActiveDraftKey, writeWorkspaceDraft, type WorkspaceDraft } from './drafts';
import { getEditorShortcut } from './keyboard';
import { getTimelineView, playheadPercent, timelinePercent } from './timeline';
import { DEFAULT_PANEL_SIZES, parsePanelSizes, setPanelSize, type PanelSide, type PanelSizes } from './panelLayout';
import { chooseNodeScreenPosition } from './nodePlacement';
import { base64ToArrayBuffer, blobToBase64, isBase64, type EmbeddedProjectAsset } from './portableAssets';
import StudioNodeView from './StudioNodeView';
import ProposalReview from './ProposalReview';
import { toProjectDocument, useStudio } from './store';
import { proposalRecoveryRevision, sceneRevision, sameSceneRevision, type SceneRevisionIdentity } from './sceneRevision';
import { forgetProposalRun, readProposalRun, rememberProposalRun } from './proposalRecovery';
import { renderStageLabel, sceneOutputKey, updateSceneOutputMap, type SceneOutput } from './sceneOutputs';
import MathReport from './MathReport';
import ApproximatePreview from './ApproximatePreview';
import VisualChecks from './VisualChecks';
import type { ComponentDefinition, GraphProposalReview, MathFinding, NodeExplanation, ProjectAsset, ProjectDocument, RenderJob, SavedGraphComponentSummary, SceneConfig, SceneDocument, SearchResult, StudioEdge, StudioNode, TimelineEvent, ValidationIssue, VisualFinding } from './types';
import { validationFocusTarget } from './validationFocus';
import { animationGroupOwners, isAnimationGroupInput, isPortConnectionCompatible, isTimelineAnimation } from './connectionValidation';
import { validateArrayParameter } from './parameterValidation';

const nodeTypes = { studio: StudioNodeView };
const MonacoCodeEditor = lazy(() => import('./MonacoCodeEditor'));
const DOCK_TABS = ['Timeline', 'History', 'Assets', 'Code', 'AI Search', 'Logs'] as const;
const EMPTY_SCENES: SceneDocument[] = [];
type DockTab = typeof DOCK_TABS[number];
type PendingProjectAsset = { localId: string; name: string; mediaType: string; dataBase64: string };
type PortableProjectFile = { format: 'manim-studio-project'; formatVersion: 1; project: ProjectDocument; embeddedAssets: EmbeddedProjectAsset[] };
type ParabolaLesson = { projectId: string; shiftNodeId: string; baselineShiftY: number; step: 'select-shift' | 'change-shift' | 'preview' | 'export' | 'complete' };
type DiagnosticFocus = { identity: SceneRevisionIdentity; issue: ValidationIssue };

function projectFromApi(project: ProjectDocument): ProjectDocument {
  return project;
}

function makeStarterGraph(components: ComponentDefinition[]): ProjectDocument {
  const byId = new Map(components.map((component) => [component.id, component]));
  const circle = byId.get('geometry.circle')!;
  const create = byId.get('animation.create')!;
  const shift = byId.get('animation.shift')!;
  const now = new Date().toISOString();
  return {
    schemaVersion: '1.0.0', id: crypto.randomUUID(), name: 'Circle transformation',
    graph: {
      schemaVersion: '1.0.0',
      nodes: [
        { id: 'circle', componentId: circle.id, parameters: { radius: 1.2, color: '#58a6ff' }, position: { x: 300, y: 160 } },
        { id: 'draw', componentId: create.id, parameters: {}, position: { x: 630, y: 125 } },
        { id: 'move', componentId: shift.id, parameters: { x: 2.5, y: 0 }, position: { x: 630, y: 290 } },
      ],
      edges: [
        { id: 'edge-circle-draw', source: 'circle', target: 'draw', sourceHandle: 'object', targetHandle: 'object' },
        { id: 'edge-circle-move', source: 'circle', target: 'move', sourceHandle: 'object', targetHandle: 'object' },
      ],
    },
    timeline: [
      { id: 'event-draw', nodeId: 'draw', start: 0, duration: 1.2 },
      { id: 'event-move', nodeId: 'move', start: 1.2, duration: 1.5 },
    ],
    scene: { background: '#101722', quality: 'preview', frameRate: 30, frameWidth: 14.222, frameHeight: 8 },
    createdAt: now, updatedAt: now,
  };
}

function apiGraph(nodes: StudioNode[], edges: ReturnType<typeof useStudio.getState>['edges']) {
  const project = toProjectDocument({ ...useStudio.getState(), nodes, edges });
  return project.graph;
}

function captureSceneIdentity(state: ReturnType<typeof useStudio.getState>, draftKey: string | null, fallbackSceneId: string): SceneRevisionIdentity {
  const projectId = state.project?.id ?? draftKey ?? 'unsaved';
  const sceneId = state.project?.activeSceneId ?? fallbackSceneId;
  return {
    projectId,
    sceneId,
    revision: sceneRevision(projectId, sceneId, apiGraph(state.nodes, state.edges), state.timeline, state.scene),
  };
}

function sceneIdForDraft(project: ProjectDocument | null, draftKey: string | null) {
  return project?.activeSceneId ?? project?.scenes?.[0]?.id ?? project?.id ?? draftKey ?? 'main';
}

function proposalScene(state: ReturnType<typeof useStudio.getState>, identity: SceneRevisionIdentity) {
  return { graph: apiGraph(state.nodes, state.edges), timeline: state.timeline, scene: state.scene,
    projectId: identity.projectId, sceneId: identity.sceneId };
}

function StudioWorkspace() {
  const { screenToFlowPosition, getNode, setCenter, fitView } = useReactFlow();
  const flowCanvasRef = useRef<HTMLDivElement | null>(null);
  const componentsQuery = useStudioQueryComponents();
  const projectsQuery = useStudioQueryProjects();
  const examplesQuery = useStudioQueryExamples();
  const savedComponentsQuery = useStudioQuerySavedComponents();
  const healthQuery = useStudioQueryHealth();
  const nodes = useStudio((state) => state.nodes);
  const edges = useStudio((state) => state.edges);
  const timeline = useStudio((state) => state.timeline);
  const [playheadTime, setPlayheadTime] = useState(0);
  const [previewMode, setPreviewMode] = useState<'manim' | 'approximate'>('manim');
  const previewVideoRef = useRef<HTMLVideoElement>(null);
  const [previewFrame, setPreviewFrame] = useState<{ blob: Blob; time: number; durationMs: number; identity: SceneRevisionIdentity } | null>(null);
  const [previewFrameUrl, setPreviewFrameUrl] = useState<string | null>(null);
  const [previewFrameLoading, setPreviewFrameLoading] = useState(false);
  const [previewFrameError, setPreviewFrameError] = useState<string | null>(null);
  const previewFrameRequestRef = useRef(0);
  const [openingExample, setOpeningExample] = useState(false);
  const [parabolaLesson, setParabolaLesson] = useState<ParabolaLesson | null>(null);
  const scene = useStudio((state) => state.scene);
  const currentProject = useStudio((state) => state.project);
  const renderHistoryQuery = useStudioQueryRenderHistory(currentProject?.id);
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
  const compileIssues = currentOutput?.compileIssues ?? [];
  const job = currentOutput?.job ?? null;
  const renderActive = job?.status === 'queued' || job?.status === 'running';
  const currentGraph = useMemo(() => apiGraph(nodes, edges), [nodes, edges]);
  const currentIdentity = useMemo<SceneRevisionIdentity>(() => {
    const projectId = currentProject?.id ?? activeDraftKeyRef.current ?? 'unsaved';
    return {
      projectId,
      sceneId: currentSceneId,
      revision: sceneRevision(projectId, currentSceneId, currentGraph, timeline, scene),
    };
  }, [currentProject?.id, currentSceneId, currentGraph, timeline, scene]);
  const compiledStale = Boolean(currentOutput?.compiledIdentity && !sameSceneRevision(currentOutput.compiledIdentity, currentIdentity));
  const renderStale = Boolean(currentOutput?.renderIdentity && !sameSceneRevision(currentOutput.renderIdentity, currentIdentity));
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
      if (scope === currentOutputKey) {
        setBusy(null);
        // Show the finished video instead of an older still captured at the same playhead.
        if (data.status === 'succeeded') setPreviewFrame(null);
        if (data.status === 'succeeded') setMessage({ kind: 'success', text: 'Render finished. MP4 artifact verified.' });
        if (data.status === 'failed') setMessage({ kind: 'error', text: data.message ?? 'Render failed.' });
      }
    });
  }, [renderQueries, activeRenderEntries, updateSceneOutput, currentOutputKey, currentProject?.id, renderHistoryQuery.refetch]);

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

  const save = useCallback(async () => {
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
      setMessage({ kind: 'success', text: importingAssetCount ? `Project saved with ${importingAssetCount} imported asset${importingAssetCount === 1 ? '' : 's'}.` : 'Project saved locally.' });
    } catch (error) {
      if (projectPersisted) void projectsQuery.refetch();
      setMessage({ kind: 'error', text: projectPersisted ? 'Project saved, but some imported assets could not be uploaded. Save again to retry.' : error instanceof Error ? error.message : 'Could not save project.' });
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
    } catch (error) {
      setMessage({ kind: 'error', text: error instanceof Error ? error.message : 'Asset upload failed.' });
    } finally {
      setAssetUploading(false);
    }
  }, [assets]);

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
    } catch (error) {
      setMessage({ kind: 'error', text: error instanceof Error ? error.message : 'Asset deletion failed.' });
    }
  }, [assets]);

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
    setPreviewFrameLoading(true);
    setPreviewFrameError(null);
    try {
      const result = await api.previewFrame(currentGraph, timeline, scene, time);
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
      if (requestId === previewFrameRequestRef.current) setPreviewFrameLoading(false);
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

  const render = useCallback(async () => {
    setBusy('render');
    setMessage(null);
    let requestIdentity: SceneRevisionIdentity | null = null;
    try {
      const state = useStudio.getState();
      const identity = captureSceneIdentity(state, activeDraftKeyRef.current, currentSceneId);
      requestIdentity = identity;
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
      const result = await api.render(state.project?.id ?? null, requestGraph, state.timeline, state.scene, identity.sceneId, identity.revision, sceneName);
      updateSceneOutput(identity, (previous) => ({ ...previous, job: result, renderIdentity: identity }));
      if (sameSceneRevision(identity, currentIdentity)) {
        setDockTab('Logs');
        setLogs(`Render ${result.status}: ${result.message ?? 'queued'}\n`);
      }
    } catch (error) {
      setBusy(null);
      if (requestIdentity && sameSceneRevision(requestIdentity, currentIdentity)) {
        setMessage({ kind: 'error', text: error instanceof Error ? error.message : 'Could not start render.' });
      }
    }
  }, [currentIdentity, currentSceneId, projectScenes, updateSceneOutput]);

  const cancelRender = useCallback(async () => {
    if (!job || !currentOutput?.renderIdentity) return;
    try {
      const cancelled = await api.cancelRender(job.id);
      updateSceneOutput(currentOutput.renderIdentity, (previous) => ({ ...previous, job: cancelled }));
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
    if (!window.confirm(`Delete “${project.name}” from your library? Its scenes, render history and uploaded assets are removed. This cannot be undone.`)) return;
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
      setMessage({ kind: 'success', text: `Deleted ${project.name}.` });
    } catch (error) {
      setMessage({ kind: 'error', text: error instanceof Error ? error.message : 'Could not delete the project.' });
    } finally {
      setBusy(null);
    }
  }, [busy, loadProject, newDraftsCache, projectsQuery]);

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
      const created = await api.createProject(editableCopy);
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
      setMessage({ kind: 'error', text: error instanceof Error ? error.message : 'Could not open the example.' });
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
      const parsed = JSON.parse(await file.text()) as ProjectDocument | PortableProjectFile;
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
        let status = await api.proposalRun(id, run.controller.signal);
        if (pendingProposal.current !== run) return;
        if (status.status === 'superseded' && status.repairRunId) {
          status = await api.proposalRun(status.repairRunId, run.controller.signal);
          if (pendingProposal.current !== run) return;
        }
        if (status.projectId !== run.identity.projectId || status.sceneId !== run.identity.sceneId) {
          forgetProposalRun(run.identity, id);
          finish();
          return;
        }
        if (status.status === 'ready_for_review' && status.proposal) {
          rememberProposalRun(recovery, status.id);
          setProposal({ review: { ...status.proposal, runId: status.id }, identity: run.identity });
          setAssistantResults(status.proposal.retrievedComponents);
          finish();
          return;
        }
        if (['created', 'retrieving', 'proposing', 'validating', 'repairing'].includes(status.status)) {
          timer = window.setTimeout(() => void poll(), 1000);
          return;
        }
        forgetProposalRun(run.identity, id);
        if (status.status === 'failed' || status.status === 'budget_exhausted') {
          setMessage({ kind: 'error', text: status.status === 'failed'
            ? 'The interrupted proposal failed. You can request a new proposal.'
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

  const generateGraph = useCallback(() => {
    if (assistantQuery.trim()) return requestProposal('generate', assistantQuery, []);
  }, [assistantQuery, requestProposal]);

  const repairGraph = useCallback(() => {
    if (compileIssues.length) return requestProposal('repair',
      assistantQuery.trim() || 'Repair the current graph while preserving its intended animation.', compileIssues);
  }, [assistantQuery, compileIssues, requestProposal]);

  const canRepairVisualFinding = (finding: VisualFinding) => {
    if (renderStale || !job?.revision || !finding.boundsPx) return false;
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
      setDockTab('Timeline');
    } catch (error) {
      setMessage({ kind: 'error', text: error instanceof Error ? error.message : 'Could not apply the proposal.' });
    } finally {
      setProposalDecision(null);
    }
  }, [assistantRepairing, currentSceneId, markSaved, proposal, proposalDecision]);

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
  }, [compile, save]);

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

  return (
    <div className="studio-shell">
      <header className="topbar">
        <div className="brand-lockup">
          <div className="brand-mark"><Shapes size={18} strokeWidth={2.2} /></div>
          <div className="brand-name">manim<span>studio</span><small>EARLY ACCESS</small></div>
        </div>
        <div className="project-bar">
          <div className="project-crumb">WORKSPACE <span>/</span></div>
          <input aria-label="Project name" className="project-name" value={projectName} onChange={(event) => { setProjectName(event.target.value); useStudio.setState({ dirty: true }); }} />
          {projectScenes.length > 0 && <div className="open-control scene-control"><select aria-label="Active scene" value={activeSceneId} onChange={(event) => switchScene(event.target.value)}>{projectScenes.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}</select><ChevronDown size={12} /></div>}
          <span className={`save-state ${saveLabel === 'Saved' ? '' : 'unsaved'}`} title={currentProject ? undefined : 'This project is not in your library yet. Save to keep it.'}><span />{saveLabel}</span>
          {currentProject && <button className="icon-button" onClick={() => void deleteCurrentProject()} disabled={busy !== null} aria-label="Delete project" title="Delete project from your library"><Trash2 size={13} /></button>}
        </div>
        <div className="top-actions">
          <div className={`engine-status ${healthQuery.data?.manimCE ? 'online' : 'offline'}`} title={healthQuery.data?.manimCE ? `ManimCE ${healthQuery.data.manimCE}` : 'ManimCE not detected'}>
            <span className="status-dot" />{healthQuery.data?.manimCE ? 'ManimCE ready' : 'Manim unavailable'}
          </div>
          <button className="button button-quiet compact" onClick={newProject} title="New project" aria-label="New project"><FilePlus2 size={15} /><span className="top-action-label">New</span></button>
          <button className="button button-quiet compact" onClick={() => void createScene()} title="Create scene" aria-label="Create scene" disabled={busy === 'save'}><Plus size={15} /><span className="top-action-label">Scene</span></button>
          <div className="open-control example-control"><Shapes size={14} /><select aria-label="Load example" value="" disabled={openingExample || !examplesQuery.data?.length} onChange={(event) => void openExample(event.target.value)}><option value="">{openingExample ? 'Opening' : 'Examples'}</option>{(examplesQuery.data ?? []).map((example) => <option key={example.id} value={example.id}>{example.name}</option>)}</select><ChevronDown size={12} /></div>
          <div className="open-control"><FolderOpen size={15} /><select aria-label="Open project" value="" onChange={(event) => openProject(event.target.value)}><option value="">Open</option>{(projectsQuery.data ?? []).map((item) => <option key={item.id} value={item.id}>{item.name}{projectsWithDrafts.has(item.id) ? ' · unsaved changes' : ''}</option>)}{recoverableDrafts.filter((item) => item.key !== activeDraftKeyRef.current && !(item.projectId && savedProjectIds.has(item.projectId))).map((item) => <option key={item.key} value={`draft:${encodeURIComponent(item.key)}`}>Recover: {item.projectName}</option>)}</select><ChevronDown size={12} /></div>
          <button className="button button-quiet compact" onClick={exportProject} aria-label="Export project"><ArrowDownToLine size={15} /><span className="top-action-label">Export</span></button>
          <button className="button button-outline compact" onClick={() => importRef.current?.click()} aria-label="Import project"><ArrowUpFromLine size={15} /><span className="top-action-label">Import</span></button>
          <input ref={importRef} type="file" accept="application/json,.json" hidden onChange={(event) => void importProject(event)} />
          <button className="button button-save compact" onClick={() => void save()} aria-label={busy === 'save' ? 'Saving project' : 'Save project'} disabled={busy === 'save'}><Save size={15} /><span className="top-action-label">{busy === 'save' ? 'Saving' : 'Save'}</span></button>
          <span className="top-separator" />
          <button className="button button-compile compact" onClick={() => void compile()} aria-label={busy === 'compile' ? 'Compiling scene' : 'Compile scene'} disabled={busy === 'compile'}><Code2 size={15} /><span className="top-action-label">{busy === 'compile' ? 'Compiling' : 'Compile'}</span></button>
          <button className="button button-render compact" onClick={() => void render()} aria-label={busy === 'render' ? 'Starting render' : 'Render scene'} disabled={busy === 'render' || job?.status === 'queued' || job?.status === 'running'}><Play size={14} fill="currentColor" /><span className="top-action-label">{busy === 'render' ? 'Starting' : 'Render'}</span></button>
        </div>
      </header>

      {message && <div className={`toast toast-${message.kind}`}><span>{message.kind === 'success' ? <Check size={15} /> : <AlertCircle size={15} />}{message.text}</span><button onClick={() => setMessage(null)} aria-label="Dismiss"><X size={14} /></button></div>}

      <main className="workspace-grid" style={{ '--library-panel-width': `${panelSizes.library}px`, '--inspector-panel-width': `${panelSizes.inspector}px` } as CSSProperties}>
        <aside className="library-panel panel">
          <div className="panel-heading"><div><span className="eyebrow">BUILD</span><h2>Components</h2></div><div className="library-heading-actions"><button className="icon-button" aria-label="Save graph as reusable component" title="Save selected nodes as a reusable graph, or save the whole scene when none are selected" disabled={!nodes.length} onClick={() => { setTemplateName(`${projectName} graph`); setTemplateDescription(`Reusable graph saved from ${projectName}.`); setTemplateTags(''); setSaveTemplateOpen(true); }}><Save size={15} /></button><button className="icon-button" aria-label="Component help" title="Drag a component onto the canvas"><CircleHelp size={16} /></button></div></div>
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
          <div className="library-footer"><span><span className="live-dot" /> {componentsQuery.data?.length ?? 0} registered blocks</span><span>v1.0.0</span></div>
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
              <span>{renderStageLabel(job)}</span>
              {job.status === 'queued' && job.message && <small>{job.message}</small>}
              {(job.attempt ?? 0) > 1 && <small>Attempt {job.attempt}</small>}
            </div>}
            <div className="preview-controls"><select aria-label="Preview mode" value={previewMode}
              onChange={(event) => setPreviewMode(event.target.value as 'manim' | 'approximate')}>
              <option value="manim">Manim output</option><option value="approximate">Fast geometry</option>
            </select><span><Video size={13} />{previewMode === 'approximate' ? 'Approximate' : 'ManimCE · Cairo'}{previewMode === 'manim' && previewFrameCurrent && previewFrame ? ` · ${previewFrame.time.toFixed(2)}s · ${(previewFrame.durationMs / 1000).toFixed(2)}s` : ''}</span><div><button className="text-button" onClick={() => void previewFrameAtPlayhead()} disabled={previewFrameLoading}>{previewFrameLoading ? <LoaderCircle size={13} className="spin" /> : <Gauge size={13} />}{previewFrameLoading ? 'Rendering frame' : 'Preview frame'}</button>{job && renderStale && <span className="stale-output-label">STALE OUTPUT</span>}{job?.status === 'succeeded' && job.artifactUrl && <a className="text-button" href={job.artifactUrl} download={`manim-studio-${job.id}.mp4`}><ArrowDownToLine size={13} /> Download MP4</a>}{job?.manifestUrl && <a className="text-button" href={job.manifestUrl} target="_blank" rel="noreferrer">Manifest</a>}{job?.manifestUrl && job.visualStatus && <VisualChecks key={job.id} job={job} onJump={jumpToVisualFinding} canRepair={canRepairVisualFinding} onRepair={(index) => void repairVisualFinding(index)} repairing={assistantRepairing} />}<select aria-label="Render quality" value={scene.quality} onChange={(event) => setScene({ ...scene, quality: event.target.value as SceneConfig['quality'] })}><option value="preview">Preview · 480p</option><option value="production">Production · 1080p</option></select>{(job?.status === 'queued' || job?.status === 'running') && <button className="text-button danger-text" onClick={() => void cancelRender()}>Cancel</button>}</div>{previewFrameError && <span className="preview-frame-error" role="alert">{previewFrameError}</span>}</div>
            {activeParabolaLesson && <section className="lesson-card" aria-label={`Lesson step ${activeParabolaLesson.step === 'select-shift' || activeParabolaLesson.step === 'change-shift' ? 1 : activeParabolaLesson.step === 'preview' ? 2 : 3} of 3`}>
              <div className="lesson-eyebrow">FIRST LESSON · PARABOLA</div>
              {activeParabolaLesson.step === 'select-shift' && <><strong>1. Change the vertical shift</strong><p>Select the Shift block to edit how far the curve moves up or down.</p><button className="button button-outline compact" onClick={() => focusValidationIssue({ code: 'lesson.focus', message: 'Select the vertical shift block.', nodeId: activeParabolaLesson.shiftNodeId, edgeId: null })}>Select Shift block</button></>}
              {activeParabolaLesson.step === 'change-shift' && <><strong>1. Change the vertical shift</strong><p>In Properties, change the Shift block’s <code>y</code> value. Positive values move the parabola up.</p></>}
              {activeParabolaLesson.step === 'preview' && <><strong>2. Preview your change</strong><p>Capture a still frame at 5 seconds to see the shifted curve.</p><button className="button button-compile compact" onClick={() => void previewFrameAtPlayhead(5)} disabled={previewFrameLoading}>{previewFrameLoading ? 'Rendering frame' : 'Preview at 5.00s'}</button></>}
              {activeParabolaLesson.step === 'export' && <><strong>3. Export an MP4</strong><p>Render the edited scene, then download the verified MP4 from the preview panel.</p><button className="button button-render compact" onClick={() => void render()} disabled={busy === 'render' || job?.status === 'queued' || job?.status === 'running'}>{busy === 'render' ? 'Starting render' : 'Render MP4'}</button></>}
              {activeParabolaLesson.step === 'complete' && <><strong>MP4 ready</strong><p>Your video is ready. Use Download MP4 above to save it.</p></>}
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

      <section className="dock-panel panel">
        <div className="dock-tabs">
          <div className="dock-tab-list">{DOCK_TABS.map((tab) => <button key={tab} className={`dock-tab ${dockTab === tab ? 'active' : ''}`} onClick={() => setDockTab(tab)}>{tab === 'Timeline' ? <Clock3 size={14} /> : tab === 'History' ? <HistoryIcon size={14} /> : tab === 'Assets' ? <FilePlus2 size={14} /> : tab === 'Code' ? <Code2 size={14} /> : tab === 'AI Search' ? <Sparkles size={14} /> : <Terminal size={14} />}{tab}{tab === 'Code' && compiledCode && <span className="tab-state-dot" />}</button>)}</div>
          <div className="dock-actions">{dockTab === 'Timeline' && <button className="icon-button" onClick={() => setTimeline([])} title="Clear timeline"><Trash2 size={14} /></button>}{dockTab === 'History' && <button className="text-button" onClick={() => void renderHistoryQuery.refetch()}><HistoryIcon size={13} /> Refresh history</button>}{dockTab === 'Assets' && <span className="retrieval-badge">PROJECT MEDIA</span>}{dockTab === 'Code' && <>{compiledCode && <>{compiledStale && <span className="stale-output-label">STALE CODE</span>}<button className="text-button" onClick={exportCode}><ArrowDownToLine size={13} /> Export Python</button></>}<button className="text-button" onClick={() => void compile()}><Code2 size={13} /> Refresh code</button></>}{dockTab === 'AI Search' && <span className="retrieval-badge">REGISTRY RETRIEVAL</span>}{dockTab === 'Logs' && job && <span className={`job-chip job-${job.status}`}>{job.status}</span>}</div>
        </div>
        <div className="dock-content">
          {dockTab === 'Timeline' && <TimelineEditor nodes={nodes} edges={edges} events={timeline} issue={focusedIssue?.code.startsWith('timeline.') ? focusedIssue : undefined} selectedNodeId={selectedNodeId} playheadTime={playheadTime} onPlayheadChange={setPlayheadTime} onChange={setTimeline} onSelect={setSelectedNodeId} onDelete={deleteTimelineEvent} />}
          {dockTab === 'History' && <>
            {currentProject && <SceneRevisionHistory projectId={currentProject.id} sceneId={currentSceneId} updatedAt={currentProject.updatedAt} />}
            <RenderHistoryPanel projectId={currentProject?.id ?? null} jobs={renderHistoryQuery.data ?? []} loading={renderHistoryQuery.isLoading} failed={renderHistoryQuery.isError} selectedJobId={job?.id ?? null} onSelect={selectHistoricalJob} onLogs={showHistoricalLogs} />
          </>}
          {dockTab === 'Assets' && <AssetsPanel projectId={currentProject?.id ?? null} assets={assets} uploading={assetUploading} onUpload={(file) => void uploadAsset(file)} onDelete={(assetId) => void deleteAsset(assetId)} />}
          {dockTab === 'Code' && <CodePanel code={compiledCode} sourceLine={compiledStale ? undefined : currentOutput?.sourceMap?.find((entry) => entry.nodeId === selectedNodeId)?.startLine} issues={compileIssues} findings={mathFindings} repairEnabled={Boolean(healthQuery.data?.llmConfigured)} repairing={assistantRepairing} onCompile={() => void compile()} onRepair={() => void repairGraph()} onIssue={compiledStale ? undefined : focusValidationIssue} onMathField={focusMathField} />}
          {dockTab === 'AI Search' && <>
            {proposal && <ProposalReview key={proposal.review.runId ?? proposal.review.ir_digest}
              proposal={proposal.review} baseGraph={currentGraph} baseTimeline={timeline} components={componentsQuery.data ?? []}
              stale={!sameSceneRevision(proposal.identity, currentIdentity)} applying={proposalDecision === 'apply'} rejecting={proposalDecision === 'reject'}
              repairing={assistantRepairing} onApply={(candidateJobId) => void applyProposal(false, candidateJobId)}
              onCommit={currentProject && !dirty ? (candidateJobId) => void applyProposal(true, candidateJobId) : undefined}
              onReject={() => void rejectProposal()} onRepair={(index) => void repairProposalCandidate(index)} />}
            {pendingProposal.current && <button className="button button-quiet compact" onClick={() => stopPendingProposal('cancelled')}>Cancel proposal</button>}
            <SearchPanel query={assistantQuery} setQuery={setAssistantQuery} results={assistantResults} loading={assistantLoading} generating={assistantGenerating || assistantRepairing || Boolean(proposalDecision)} reindexing={assistantReindexing} generationEnabled={Boolean(healthQuery.data?.llmConfigured)} semanticConfigured={Boolean(healthQuery.data?.semanticRetrievalConfigured)} onSubmit={runSearch} onSuggest={() => void suggestAnimations()} onGenerate={() => void generateGraph()} onReindex={() => void reindexKnowledge()} onRefreshDocs={() => void reindexKnowledge(true)} onAdd={(id) => addById(id)} />
          </>}
          {dockTab === 'Logs' && <LogsPanel text={logs} job={job} findings={renderStale ? undefined : mathFindings} onIssue={renderStale ? undefined : focusValidationIssue} onMathField={focusMathField} onCancel={() => void cancelRender()} />}
        </div>
      </section>

      <footer className="app-footer"><span>MANIM STUDIO <b>0.1.0</b></span><span>{healthQuery.data?.manimCE ? `ManimCE ${healthQuery.data.manimCE}` : 'ManimCE offline'} <i /> {healthQuery.data?.ffmpeg ? 'FFmpeg ready' : 'FFmpeg missing'} <i /> {healthQuery.data?.latex ? 'LaTeX ready' : 'LaTeX missing'}</span><span>LOCAL WORKSPACE</span></footer>
      {saveTemplateOpen && <div className="dialog-backdrop" onMouseDown={(event) => { if (event.target === event.currentTarget && !savingTemplate) setSaveTemplateOpen(false); }}
        onKeyDown={(event) => { if (event.key === 'Escape' && !savingTemplate) { event.stopPropagation(); setSaveTemplateOpen(false); } }}>
        <form className="saved-graph-dialog" role="dialog" aria-modal="true" aria-labelledby="saved-graph-dialog-title" onSubmit={(event) => void saveTemplate(event)}>
          <div className="dialog-eyebrow">REUSABLE COMPONENT</div>
          <h2 id="saved-graph-dialog-title">Save graph to your library</h2>
          <p>Selected nodes will be saved. With no selection, the full scene graph is saved. The graph must pass Studio validation before it is stored.</p>
          <label className="dialog-field"><span>Name</span><input autoFocus required maxLength={120} value={templateName} onChange={(event) => setTemplateName(event.target.value)} /></label>
          <label className="dialog-field"><span>Description</span><textarea required maxLength={500} rows={3} value={templateDescription} onChange={(event) => setTemplateDescription(event.target.value)} /></label>
          <label className="dialog-field"><span>Tags <small>comma separated</small></span><input maxLength={800} value={templateTags} onChange={(event) => setTemplateTags(event.target.value)} placeholder="geometry, reveal, reusable" /></label>
          <div className="dialog-actions"><button className="button button-quiet compact" type="button" disabled={savingTemplate} onClick={() => setSaveTemplateOpen(false)}>Cancel</button><button className="button button-save compact" type="submit" disabled={savingTemplate}>{savingTemplate ? <LoaderCircle className="spin" size={14} /> : <Save size={14} />}{savingTemplate ? 'Saving' : 'Save graph'}</button></div>
        </form>
      </div>}
    </div>
  );
}

function PanelResizeHandle({ side, value, onResize }: { side: PanelSide; value: number; onResize: (side: PanelSide, value: number) => void }) {
  const drag = useRef<{ pointerId: number; startX: number; startValue: number } | null>(null);
  const label = side === 'library' ? 'Resize component library' : 'Resize inspector';

  const onPointerDown = (event: PointerEvent<HTMLDivElement>) => {
    event.preventDefault();
    event.currentTarget.setPointerCapture(event.pointerId);
    drag.current = { pointerId: event.pointerId, startX: event.clientX, startValue: value };
  };
  const onPointerMove = (event: PointerEvent<HTMLDivElement>) => {
    const current = drag.current;
    if (!current || current.pointerId !== event.pointerId) return;
    const direction = side === 'library' ? 1 : -1;
    onResize(side, current.startValue + (event.clientX - current.startX) * direction);
  };
  const onPointerEnd = (event: PointerEvent<HTMLDivElement>) => {
    if (drag.current?.pointerId === event.pointerId) drag.current = null;
  };
  const onKeyDown = (event: ReactKeyboardEvent<HTMLDivElement>) => {
    if (event.key !== 'ArrowLeft' && event.key !== 'ArrowRight') return;
    event.preventDefault();
    const amount = (event.shiftKey ? 24 : 8) * (event.key === 'ArrowRight' ? 1 : -1);
    const direction = side === 'library' ? 1 : -1;
    onResize(side, value + amount * direction);
  };

  return <div className="panel-resizer" role="separator" aria-label={label} aria-orientation="vertical"
    aria-valuemin={side === 'library' ? 180 : 240} aria-valuemax={side === 'library' ? 300 : 360}
    aria-valuenow={value} aria-valuetext={`${value} pixels`} tabIndex={0}
    onPointerDown={onPointerDown} onPointerMove={onPointerMove} onPointerUp={onPointerEnd} onPointerCancel={onPointerEnd} onKeyDown={onKeyDown} />;
}

function useStudioQueryComponents() {
  return useQueryWrapper(['components'], api.components, 30_000);
}
function useStudioQueryProjects() {
  return useQueryWrapper(['projects'], api.projects, 3_000);
}
function useStudioQueryExamples() {
  return useQueryWrapper(['examples'], api.examples, 60_000);
}
function useStudioQuerySavedComponents() {
  return useQueryWrapper(['saved-components'], api.savedComponents, 10_000);
}
function useStudioQueryHealth() {
  return useQueryWrapper(['health'], api.health, 30_000);
}
function useStudioQueriesRenders(ids: string[]) {
  return useTanstackQueries({ queries: ids.map((id) => ({
    queryKey: ['render', id],
    queryFn: () => api.renderJob(id),
    staleTime: 0,
    refetchInterval: (query: { state: { data?: RenderJob } }) => query.state.data && ['succeeded', 'failed', 'cancelled'].includes(query.state.data.status) ? false : 900,
  })) });
}
function useStudioQueryRenderHistory(projectId: string | undefined) {
  return useQueryWrapper(['render-history', projectId], () => api.renders(projectId!), 2_500, Boolean(projectId));
}
function SceneRevisionHistory({ projectId, sceneId, updatedAt }: { projectId: string; sceneId: string; updatedAt: string }) {
  const query = useQueryWrapper(['scene-revisions', projectId, sceneId, updatedAt], () => api.sceneRevisions(projectId, sceneId), 15_000, true);
  if (query.isError) return <p className="revision-history" role="status">Could not load saved scene revisions.</p>;
  if (!query.data?.length) return null;
  return <details className="revision-history" open>
    <summary>Saved scene revisions</summary>
    <ul>{query.data.map((entry) => <li key={entry.id}>
      <strong>{entry.patch.reason}</strong> <time dateTime={entry.applied_at}>{new Date(entry.applied_at).toLocaleString()}</time>
    </li>)}</ul>
  </details>;
}
function useQueryWrapper<T>(key: unknown[], queryFn: () => Promise<T>, staleTime: number, enabled = true) {
  // A tiny indirection keeps query policy next to the workspace while all remote state stays in TanStack Query.
  return useTanstackQuery({ queryKey: key, queryFn, staleTime, enabled, refetchInterval: key[0] === 'render' && enabled ? 900 : false });
}

function LibraryItem({ component, onAdd }: { component: ComponentDefinition; onAdd: () => void }) {
  const requiredInputs = component.inputs.filter((port) => port.required);
  return <button className="library-item" draggable onClick={onAdd}
    onDragStart={(event: DragEvent<HTMLButtonElement>) => { event.dataTransfer.setData('application/manim-component', component.id); event.dataTransfer.effectAllowed = 'copy'; }}>
    <span className={`library-item-icon accent-${component.category.toLowerCase()}`}><Shapes size={14} /></span>
    <span className="library-item-copy"><strong>{component.name}</strong><small>{component.description}</small>{requiredInputs.length > 0 && <small className="library-input-hint">Needs {requiredInputs.map((port) => port.label).join(' · ')}</small>}</span>
    <Plus size={14} className="library-add" />
  </button>;
}

function GraphCanvas({ components, onSelect, onRemove, canvasRef }: { components: ComponentDefinition[]; onSelect: (id: string | null) => void; onRemove: (ids: string[], edgeIds: string[]) => void; canvasRef: { current: HTMLDivElement | null } }) {
  const nodes = useStudio((state) => state.nodes);
  const edges = useStudio((state) => state.edges);
  const setNodes = useStudio((state) => state.setNodes);
  const setEdges = useStudio((state) => state.setEdges);
  const connect = useStudio((state) => state.connect);
  const addNode = useStudio((state) => state.addNode);
  const beginHistory = useStudio((state) => state.beginHistory);
  const { screenToFlowPosition } = useReactFlow();

  // Deletions arrive through onDelete as one batch, so a node and its connections
  // share a single undo step. Change handlers apply everything else.
  const onNodesChange = useCallback((changes: NodeChange<StudioNode>[]) => {
    const remainingChanges = changes.filter((change) => change.type !== 'remove');
    if (remainingChanges.length) setNodes(applyNodeChanges(remainingChanges, useStudio.getState().nodes));
  }, [setNodes]);

  const onEdgesChange = useCallback((changes: EdgeChange[]) => {
    const remainingChanges = changes.filter((change) => change.type !== 'remove');
    if (remainingChanges.length) setEdges(applyEdgeChanges(remainingChanges, useStudio.getState().edges));
  }, [setEdges]);

  const onDelete = useCallback(({ nodes: removedNodes, edges: removedEdges }: { nodes: StudioNode[]; edges: StudioEdge[] }) => {
    onRemove(removedNodes.map((node) => node.id), removedEdges.map((edge) => edge.id));
  }, [onRemove]);

  const isValidConnection = useCallback((connection: Connection | StudioEdge) => {
    const source = nodes.find((node) => node.id === connection.source);
    const target = nodes.find((node) => node.id === connection.target);
    if (!source || !target || source.id === target.id) return false;
    const output = source.data.outputs.find((port) => port.id === (connection.sourceHandle ?? 'object'));
    const input = target.data.inputs.find((port) => port.id === (connection.targetHandle ?? 'object'));
    if (!output || !input || !isPortConnectionCompatible(output, input)) return false;
    if (!input.multiple && edges.some((edge) => edge.target === target.id && edge.targetHandle === input.id)) return false;
    if (isAnimationGroupInput(input)) {
      const owners = animationGroupOwners(nodes, edges);
      if (owners.has(source.id) || edges.filter((edge) => edge.target === target.id && edge.targetHandle === input.id).length >= 12) return false;
      let parent: string | undefined = target.id;
      const visited = new Set<string>();
      while (parent && !visited.has(parent)) {
        if (parent === source.id) return false;
        visited.add(parent);
        parent = owners.get(parent);
      }
    }
    return true;
  }, [edges, nodes]);

  const onDrop = useCallback((event: DragEvent<HTMLDivElement>) => {
    event.preventDefault();
    const id = event.dataTransfer.getData('application/manim-component');
    const component = components.find((item) => item.id === id);
    if (!component) return;
    addNode(component, screenToFlowPosition({ x: event.clientX, y: event.clientY }));
  }, [addNode, components, screenToFlowPosition]);

  return <div className="flow-canvas" ref={canvasRef} onDrop={onDrop} onDragOver={(event) => { event.preventDefault(); event.dataTransfer.dropEffect = 'copy'; }}>
    <ReactFlow nodes={nodes} edges={edges} nodeTypes={nodeTypes} onNodesChange={onNodesChange} onEdgesChange={onEdgesChange} onDelete={onDelete}
      onConnect={connect} isValidConnection={isValidConnection} onNodeDragStart={beginHistory} onNodeClick={(_, node) => onSelect(node.id)}
      onPaneClick={() => onSelect(null)} onSelectionChange={({ nodes: selected }) => onSelect(selected[0]?.id ?? null)}
      fitView fitViewOptions={{ padding: 0.24 }} minZoom={0.2} maxZoom={1.7} deleteKeyCode={['Backspace', 'Delete']}
      defaultEdgeOptions={{ type: 'smoothstep', animated: true }} connectionLineStyle={{ stroke: '#63d6c7', strokeWidth: 2 }}>
      <Background variant={BackgroundVariant.Dots} color="#293441" gap={19} size={1.2} />
      <MiniMap pannable zoomable nodeColor={(node) => {
        const studioNode = node as StudioNode;
        return studioNode.data.category === 'Animation' ? '#d19b64' : studioNode.data.category === 'Physics' ? '#aa8fe8' : studioNode.data.category === 'Control' ? '#e58bac' : '#55c4b6';
      }} maskColor="rgba(9, 13, 20, 0.78)" />
      <Controls position="bottom-left" showInteractive={false} />
      {nodes.length === 0 && <div className="canvas-empty"><div className="canvas-empty-mark"><Plus size={18} /></div><strong>Start with a component</strong><span>Drag one from the library or click a block to add it.</span></div>}
    </ReactFlow>
  </div>;
}

function Inspector({ node, issue, onAddTimeline, canExplain, explaining, explanation, onExplain }: { node: StudioNode; issue?: ValidationIssue; onAddTimeline: () => void; canExplain: boolean; explaining: boolean; explanation: NodeExplanation | null; onExplain: () => void }) {
  const updateParameter = useStudio((state) => state.updateParameter);
  const parameterList = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!issue?.parameters?.length) return;
    const field = parameterList.current?.querySelector<HTMLElement>('.parameter-diagnostic input, .parameter-diagnostic select, .parameter-diagnostic textarea');
    field?.scrollIntoView({ block: 'nearest' });
    field?.focus({ preventScroll: true });
  }, [issue]);
  const component = useStudio((state) => state.components.find((item) => item.id === node.data.componentId));
  const hasFunctionInput = useStudio((state) => state.edges.some((edge) => edge.target === node.id && edge.targetHandle === 'function'));
  const parameters = Object.entries(component?.parameters ?? {}).filter(([name]) => {
    if (node.data.kind !== 'control_verify_expression') return true;
    if (name === 'expression') return !hasFunctionInput;
    if (name === 'interval') return node.data.parameters.restrict_interval === true;
    if (name === 'point' || name === 'direction') return node.data.parameters.operation === 'limit';
    return true;
  });
  const isAnimation = isTimelineAnimation(node.data);
  const event = useStudio((state) => state.timeline.find((item) => item.nodeId === node.id));
  const groupName = useStudio((state) => {
    const owner = animationGroupOwners(state.nodes, state.edges).get(node.id);
    return state.nodes.find((candidate) => candidate.id === owner)?.data.name;
  });
  return <div className="inspector-content">
    <div className="inspector-title"><span className={`inspector-icon accent-${node.data.category.toLowerCase()}`}><Shapes size={15} /></span><div><strong>{node.data.name}</strong><small>{node.data.componentId}</small></div></div>
    <p className="inspector-description">{node.data.description}</p>
    <div className="explain-action"><button className="button button-quiet compact" disabled={!canExplain || explaining} title={canExplain ? 'Explain this block and its current values' : 'Configure an LLM provider on the API server to enable explanations'} onClick={onExplain}>{explaining ? <LoaderCircle className="spin" size={13} /> : <CircleHelp size={13} />}{explaining ? 'Explaining' : 'Explain with AI'}</button>{!canExplain && <small>LLM unavailable</small>}</div>
    {explanation && <section className="node-explanation" aria-label="AI node explanation"><p>{explanation.explanation}</p>{explanation.parameterNotes.length > 0 && <div className="explanation-notes">{explanation.parameterNotes.map((note) => <div key={note.parameter}><strong>{note.parameter.replaceAll('_', ' ')}</strong><span>{note.note}</span></div>)}</div>}{explanation.caveats.length > 0 && <ul>{explanation.caveats.map((caveat, index) => <li key={`${index}-${caveat}`}>{caveat}</li>)}</ul>}{explanation.evidence.length > 0 && <div className="explanation-sources"><span>GROUNDED IN</span>{explanation.evidence.map((item) => <a key={item.recordId} href={item.sourceUrl} target="_blank" rel="noreferrer">{item.sourceTitle}<ExternalLink size={10} /></a>)}</div>}</section>}
    <div className="form-section-label">PARAMETERS</div>
    <div className="parameter-list" ref={parameterList}>
      {parameters.map(([name, spec]) => <ParameterField key={`${node.id}-${name}`} name={name} spec={spec} value={node.data.parameters[name] ?? spec.default} onChange={(value) => updateParameter(node.id, name, value)} highlighted={issue?.parameters?.includes(name)} invalid={issue?.code === 'parameter.invalid' && issue.parameters?.includes(name)} />)}
      {!parameters.length && <div className="no-parameters">This block has no editable parameters.</div>}
    </div>
    <div className="form-section-label ports-heading">PORTS</div>
    <div className="port-list">{node.data.inputs.map((port) => <span key={`in-${port.id}`} className="port-chip"><span className={`tiny-port port-${port.type}`} />{port.label}<small>IN · {port.type}</small></span>)}{node.data.outputs.map((port) => <span key={`out-${port.id}`} className="port-chip"><span className={`tiny-port port-${port.type}`} />{port.label}<small>OUT · {port.type}</small></span>)}</div>
    {isAnimation && <div className="timeline-inspector">{groupName ? <div className="timeline-event-brief"><Clock3 size={13} /> Timed by {groupName}</div> : event ? <div className="timeline-event-brief"><Clock3 size={13} /> Timeline · starts {event.start.toFixed(1)}s · {event.duration.toFixed(1)}s</div> : <button className="button button-outline full-width" onClick={onAddTimeline}><Plus size={14} /> Add to timeline</button>}</div>}
  </div>;
}

function ParameterField({ name, spec, value, onChange, highlighted, invalid }: { name: string; spec: ComponentDefinition['parameters'][string]; value: unknown; onChange: (value: unknown) => void; highlighted?: boolean; invalid?: boolean }) {
  const label = name.replaceAll('_', ' ');
  const className = highlighted ? 'parameter-field parameter-diagnostic' : 'parameter-field';
  if (spec.type === 'color') return <label className={className}><span>{label}</span><div className="color-control"><input aria-label={label} aria-invalid={invalid || undefined} type="color" value={typeof value === 'string' ? value : '#58a6ff'} onChange={(event) => onChange(event.target.value)} /><code>{String(value)}</code></div></label>;
  if (spec.type === 'boolean') return <label className={className}><span>{label}</span><input aria-label={label} aria-invalid={invalid || undefined} type="checkbox" checked={value === true} onChange={(event) => onChange(event.target.checked)} /></label>;
  if (spec.type === 'enum') return <label className={className}><span>{label}</span><select aria-invalid={invalid || undefined} value={String(value)} onChange={(event) => onChange(event.target.value)}>{(spec.options ?? []).map((option) => <option key={option} value={option}>{option}</option>)}</select></label>;
  if (['vector', 'vector3', 'vector_list', 'matrix', 'text_list', 'number_list', 'color_list', 'text_matrix'].includes(spec.type)) return <JsonParameter name={label} spec={spec} value={value} onCommit={onChange} className={className} invalid={invalid} />;
  if (spec.type === 'number' || spec.type === 'integer') return <NumberParameter label={label} spec={spec} value={value} onCommit={onChange} className={className} invalid={invalid} />;
  return <label className={className}><span>{label}</span><input aria-invalid={invalid || undefined} type="text" value={String(value ?? '')} maxLength={spec.max_length} onChange={(event) => onChange(event.target.value)} /></label>;
}

function NumberParameter({ label, spec, value, onCommit, className, invalid }: { label: string; spec: ComponentDefinition['parameters'][string]; value: unknown; onCommit: (value: unknown) => void; className: string; invalid?: boolean }) {
  const integer = spec.type === 'integer';
  const committed = typeof value === 'number' && Number.isFinite(value) ? String(value) : '';
  // Keep the typed text locally so clearing or half-typing a value never stores 0, NaN or null.
  const [text, setText] = useState(committed);
  useEffect(() => {
    setText((current) => current.trim() !== '' && Number(current) === Number(committed) ? current : committed);
  }, [committed]);
  const parse = (raw: string) => {
    const parsed = Number(raw);
    return raw.trim() === '' || !Number.isFinite(parsed) || (integer && !Number.isInteger(parsed)) ? null : parsed;
  };
  const draftInvalid = parse(text) === null;
  return <label className={className}><span>{label}</span><input aria-invalid={invalid || draftInvalid || undefined} type="number" min={spec.min} max={spec.max} step={integer ? 1 : 0.1}
    title={draftInvalid ? `Enter ${integer ? 'a whole number' : 'a number'}; the last valid value (${committed}) is kept.` : undefined}
    value={text} onChange={(event) => {
      setText(event.target.value);
      const parsed = parse(event.target.value);
      if (parsed !== null) onCommit(parsed);
    }} onBlur={() => setText(committed)} /></label>;
}

function JsonParameter({ name, spec, value, onCommit, className, invalid }: { name: string; spec: ComponentDefinition['parameters'][string]; value: unknown; onCommit: (value: unknown) => void; className: string; invalid?: boolean }) {
  const [text, setText] = useState(JSON.stringify(value));
  const [error, setError] = useState<string | undefined>();
  const helpId = useId();
  useEffect(() => { setText(JSON.stringify(value)); setError(undefined); }, [value]);
  const commit = () => {
    let parsed: unknown;
    try { parsed = JSON.parse(text); } catch { setError('Enter valid JSON.'); return; }
    const issue = validateArrayParameter(parsed, spec);
    setError(issue);
    if (!issue) onCommit(parsed);
  };
  return <label className={`${className} json-field ${error ? 'field-error' : ''}`}><span>{name}</span>
    <textarea value={text} aria-label={name} aria-invalid={Boolean(error || invalid)} aria-describedby={helpId} spellCheck={false}
      onChange={(event) => setText(event.target.value)} onBlur={commit} />
    <small id={helpId}>{error ?? 'JSON array'}</small>
  </label>;
}

function TimelineEditor({ nodes, edges, events, issue, selectedNodeId, playheadTime, onPlayheadChange, onChange, onSelect, onDelete }: { nodes: StudioNode[]; edges: StudioEdge[]; events: TimelineEvent[]; issue?: ValidationIssue; selectedNodeId: string | null; playheadTime: number; onPlayheadChange: (time: number) => void; onChange: (events: TimelineEvent[]) => void; onSelect: (id: string | null) => void; onDelete: (id: string) => void }) {
  const totalDuration = Math.max(4, ...events.map((event) => event.start + event.duration));
  const [zoomFactor, setZoomFactor] = useState(1);
  const diagnosticControl = useRef<HTMLInputElement | HTMLSelectElement | HTMLButtonElement | null>(null);
  const setDiagnosticControl = useCallback((element: HTMLInputElement | HTMLSelectElement | HTMLButtonElement | null) => {
    diagnosticControl.current = element;
  }, []);
  const diagnosticId = useId();
  useEffect(() => {
    if (!issue) return;
    const control = diagnosticControl.current;
    control?.scrollIntoView({ block: 'nearest' });
    control?.focus({ preventScroll: true });
  }, [issue]);
  const { duration, visibleDuration, viewStart } = getTimelineView(totalDuration, zoomFactor, playheadTime);
  const playheadPosition = playheadPercent(playheadTime, viewStart, visibleDuration);
  const firstTick = Math.ceil(viewStart);
  const ticks = Array.from({ length: Math.floor(viewStart + visibleDuration) - firstTick + 1 }, (_, index) => firstTick + index);
  const owners = animationGroupOwners(nodes, edges);
  const animationNodes = nodes.filter((node) => !owners.has(node.id) && isTimelineAnimation(node.data));
  return <div className="timeline-editor">
    {issue && <div className="timeline-diagnostic" id={diagnosticId}>
      <AlertCircle size={12} aria-hidden="true" />
      <span>{issue.message}{issue.start != null && issue.end != null && ` (${issue.start}–${issue.end}s)`}{issue.resolution && ` ${issue.resolution}`}</span>
    </div>}
    <div className="timeline-ruler"><span className="timeline-row-label">TRACK</span><div className="ruler-track">{ticks.map((tick) => <span key={tick} style={{ left: `${timelinePercent(tick, viewStart, visibleDuration)}%` }}>{tick}<i /></span>)}<i className="timeline-playhead" style={{ left: `${playheadPosition}%` }} /></div></div>
    <div className="timeline-rows">
      {animationNodes.length ? animationNodes.map((node) => {
        const event = events.find((entry) => entry.nodeId === node.id);
        const primary = Boolean(issue && (issue.eventId ? event?.id === issue.eventId : node.id === issue.nodeId));
        const affected = primary || Boolean(event && issue?.relatedEventId === event.id);
        const describeIssue = affected ? diagnosticId : undefined;
        const focusEasing = issue?.code === 'timeline.physics_easing';
        const usesAnalyticProjectile = node.data.kind === 'move_along_path' && edges.some((edge) =>
          edge.target === node.id && edge.targetHandle === 'path'
          && nodes.some((source) => source.id === edge.source && source.data.componentId === 'physics.projectile_path'));
        return <div className={`timeline-row ${selectedNodeId === node.id ? 'row-selected' : ''} ${affected ? 'row-diagnostic' : ''}`} key={node.id}>
          <button className="timeline-row-label" onClick={() => onSelect(node.id)}><span className="timeline-track-dot" />{node.data.name}</button>
          <div className="timeline-track">
            <i className="timeline-playhead" style={{ left: `${playheadPosition}%` }} />
            {event && <button className={`timeline-clip ${node.data.kind === 'wait' ? 'clip-wait' : ''}`} style={{ left: `${timelinePercent(event.start, viewStart, visibleDuration)}%`, width: `${Math.max(1.4, (event.duration / visibleDuration) * 100)}%` }} onClick={() => onSelect(node.id)} title={`${node.data.name}: ${event.start}s–${event.start + event.duration}s`}>
              <span>{node.data.name}</span><small>{event.duration.toFixed(1)}s</small>
            </button>}
            {!event && <button className="add-event-inline" ref={primary ? setDiagnosticControl : undefined} aria-describedby={describeIssue} onClick={() => onChange([...events, { id: crypto.randomUUID(), nodeId: node.id, start: events.reduce((end, item) => Math.max(end, item.start + item.duration), 0), duration: 1, easing: 'linear' }])}><Plus size={12} /> Add event</button>}
          </div>
          {event && <div className="timeline-edit">
            <label>Start <input ref={primary && !focusEasing ? setDiagnosticControl : undefined} aria-describedby={describeIssue} aria-label={`${node.data.name} start`} type="number" min="0" step="0.1" value={event.start} onChange={(change) => onChange(events.map((entry) => entry.id === event.id ? { ...entry, start: Math.max(0, Number(change.target.value)) } : entry))} /></label>
            <label>Dur <input aria-label={`${node.data.name} duration`} type="number" min="0.1" step="0.1" value={event.duration} onChange={(change) => onChange(events.map((entry) => entry.id === event.id ? { ...entry, duration: Math.max(0.1, Number(change.target.value)) } : entry))} /></label>
            <label>Ease <select ref={primary && focusEasing ? setDiagnosticControl : undefined} aria-describedby={focusEasing ? describeIssue : undefined} aria-label={`${node.data.name} easing`} title={usesAnalyticProjectile ? 'Projectile motion requires linear easing; choose Linear to restore a valid schedule.' : 'Animation easing'} value={event.easing ?? 'linear'} onChange={(change) => onChange(events.map((entry) => entry.id === event.id ? { ...entry, easing: change.target.value as NonNullable<TimelineEvent['easing']> } : entry))}>
              {usesAnalyticProjectile && event.easing && event.easing !== 'linear' && <option value={event.easing} disabled>{event.easing.replaceAll('_', ' ')}</option>}
              <option value="linear">Linear</option>
              {!usesAnalyticProjectile && <><option value="smooth">Smooth</option><option value="ease_in_sine">Ease in</option><option value="ease_out_sine">Ease out</option><option value="ease_in_out_sine">Ease in/out</option></>}
            </select></label>
            <button className="icon-button tiny-button" title="Remove event" onClick={() => onDelete(event.id)}><X size={12} /></button>
          </div>}
        </div>;
      }) : <div className="timeline-empty"><Clock3 size={15} /> Add an animation block to create your first timeline track.</div>}
    </div>
    <div className="timeline-foot"><span>{events.length} event{events.length === 1 ? '' : 's'} · 0–{duration.toFixed(1)}s</span><label className="timeline-playhead-control"><span>{playheadTime.toFixed(2)}s</span><input aria-label="Timeline playhead" type="range" min="0" max={duration} step="0.01" value={Math.min(playheadTime, duration)} onChange={(event) => onPlayheadChange(Number(event.target.value))} /></label><label className="timeline-zoom-control"><span>Zoom</span><input aria-label="Timeline zoom" type="range" min="1" max="4" step="0.25" value={zoomFactor} onChange={(event) => setZoomFactor(Number(event.target.value))} /></label><button onClick={() => { onPlayheadChange(0); onSelect(null); }}>RESET</button></div>
  </div>;
}

function RenderHistoryPanel({ projectId, jobs, loading, failed, selectedJobId, onSelect, onLogs }: { projectId: string | null; jobs: RenderJob[]; loading: boolean; failed: boolean; selectedJobId: string | null; onSelect: (job: RenderJob) => void; onLogs: (job: RenderJob) => void }) {
  if (!projectId) return <div className="history-empty"><HistoryIcon size={18} /><strong>Save this project to keep render history</strong><span>Renders from saved projects remain available when you reopen them.</span></div>;
  if (loading && jobs.length === 0) return <div className="history-empty"><LoaderCircle className="spin" size={17} /><strong>Loading render history</strong></div>;
  if (failed && jobs.length === 0) return <div className="history-empty"><AlertCircle size={17} /><strong>Could not load render history</strong><span>Refresh history to try again.</span></div>;
  if (jobs.length === 0) return <div className="history-empty"><HistoryIcon size={18} /><strong>No renders for this project yet</strong><span>Render the active scene to create the first history entry.</span></div>;
  return <div className="render-history-list">{jobs.map((item) => <div className={`render-history-row ${selectedJobId === item.id ? 'history-row-selected' : ''}`} key={item.id}>
    <button className="render-history-main" onClick={() => onSelect(item)} aria-pressed={selectedJobId === item.id}>
      <span className={`job-chip job-${item.status}`}>{renderStageLabel(item)}</span>
      <span className="render-history-copy"><strong>{new Date(item.createdAt).toLocaleString()}</strong><small>{item.message || (item.artifactUrl ? 'Verified MP4 is ready to preview.' : 'Open logs for render details.')}</small></span>
    </button>
    <div className="render-history-actions">{item.artifactUrl && <a className="text-button" href={item.artifactUrl} download={`manim-studio-${item.id}.mp4`}><ArrowDownToLine size={12} /> MP4</a>}{item.manifestUrl && <a className="text-button" href={item.manifestUrl} target="_blank" rel="noreferrer">Manifest</a>}<button className="text-button" onClick={() => onLogs(item)}><Terminal size={12} /> Logs</button></div>
  </div>)}</div>;
}

function EditorIssues({ issues, onIssue }: { issues: ValidationIssue[]; onIssue?: (issue: ValidationIssue) => void }) {
  if (issues.length === 0) return null;
  return <div className="code-issues">{issues.map((issue, index) => {
    const interval = issue.start != null && issue.end != null ? ` · ${issue.start}–${issue.end}s` : '';
    const parameters = issue.parameters?.length ? ` · Parameters: ${issue.parameters.join(', ')}.` : '';
    const detail = `${issue.message}${interval}${parameters}${issue.resolution ? ` ${issue.resolution}` : ''}`;
    const canFocus = onIssue && (issue.nodeId || issue.edgeId || issue.eventId);
    const title = issue.code.startsWith('timeline.') ? 'Show timeline issue' : issue.edgeId ? `Select connection ${issue.edgeId}` : `Select node ${issue.nodeId}`;
    return canFocus
      ? <button key={`${issue.code}-${index}`} type="button" title={title} onClick={() => onIssue(issue)}><AlertCircle size={12} />{detail}</button>
      : <span key={`${issue.code}-${index}`}><AlertCircle size={12} />{detail}</span>;
  })}</div>;
}

function CodePanel({ code, sourceLine, issues, findings, repairEnabled, repairing, onCompile, onRepair, onIssue, onMathField }: { code: string; sourceLine?: number; issues: ValidationIssue[]; findings?: MathFinding[]; repairEnabled: boolean; repairing: boolean; onCompile: () => void; onRepair: () => void; onIssue?: (issue: ValidationIssue) => void; onMathField: (nodeId: string, parameter: string) => void }) {
  const issueList = <EditorIssues issues={issues} onIssue={onIssue} />;
  const report = <MathReport findings={findings} onSelect={onMathField} />;
  const repairButton = issues.length > 0 && repairEnabled && <button className="button button-compile compact" onClick={onRepair} disabled={repairing}>{repairing ? <LoaderCircle className="spin" size={14} /> : <Sparkles size={14} />}{repairing ? 'Repairing graph' : 'Repair with AI'}</button>;
  if (!code) return <div className="dock-empty"><Code2 size={20} /><strong>No compiled scene yet</strong><span>Compile the current graph to inspect its deterministic ManimCE source.</span>{issueList}{report}{repairButton}<button className="button button-outline compact" onClick={onCompile}><Code2 size={14} /> Compile scene</button></div>;
  return <div className="code-panel"><div className="code-gutter"><span>GENERATED PYTHON · READ ONLY</span><span>{sourceLine == null ? 'GeneratedScene' : `Selected block · line ${sourceLine}`}</span></div>{issueList}{report}{repairButton}<div className="code-editor-shell"><Suspense fallback={<div className="monaco-loading">Loading Python editor…</div>}><MonacoCodeEditor code={code} sourceLine={sourceLine} /></Suspense></div></div>;
}

function AssetsPanel({ projectId, assets, uploading, onUpload, onDelete }: { projectId: string | null; assets: ProjectAsset[]; uploading: boolean; onUpload: (file: File) => void; onDelete: (assetId: string) => void }) {
  const inputRef = useRef<HTMLInputElement>(null);
  return <div className="assets-panel">
    <div className="assets-heading"><div><strong>Project assets</strong><span>Files are stored with the project and can be downloaded or removed.</span></div><button className="button button-outline compact" onClick={() => inputRef.current?.click()} disabled={!projectId || uploading}>{uploading ? <LoaderCircle className="spin" size={14} /> : <FilePlus2 size={14} />}{uploading ? 'Uploading' : 'Upload asset'}</button><input ref={inputRef} type="file" hidden onChange={(event) => { const file = event.target.files?.[0]; if (file) onUpload(file); event.target.value = ''; }} /></div>
    {!projectId ? <div className="assets-empty">Save this project to add assets.</div> : assets.length === 0 ? <div className="assets-empty">No assets yet. Upload an image, audio file, or other project resource.</div> : <div className="asset-list">{assets.map((asset) => <div className="asset-row" key={asset.id}><a href={api.assetUrl(projectId, asset.id)} download={asset.name}><FilePlus2 size={15} /><span><strong>{asset.name}</strong><small>{asset.mediaType} · {formatBytes(asset.sizeBytes ?? 0)}</small></span></a><button className="icon-button" aria-label={`Delete ${asset.name}`} title="Delete asset" onClick={() => onDelete(asset.id)}><X size={14} /></button></div>)}</div>}
  </div>;
}

function fileSlug(name: string): string {
  return name.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '') || 'manim-scene';
}

const IS_MAC = typeof navigator !== 'undefined' && /Mac|iPhone|iPad/.test(navigator.platform);

function portableAssetFile(asset: PendingProjectAsset): File {
  return new File([base64ToArrayBuffer(asset.dataBase64)], asset.name, { type: asset.mediaType });
}

function formatBytes(value: number): string {
  if (value < 1024) return `${value} B`;
  if (value < 1024 * 1024) return `${(value / 1024).toFixed(1)} KB`;
  return `${(value / (1024 * 1024)).toFixed(1)} MB`;
}

function SearchPanel({ query, setQuery, results, loading, generating, reindexing, generationEnabled, semanticConfigured, onSubmit, onSuggest, onGenerate, onReindex, onRefreshDocs, onAdd }: { query: string; setQuery: (query: string) => void; results: SearchResult[]; loading: boolean; generating: boolean; reindexing: boolean; generationEnabled: boolean; semanticConfigured: boolean; onSubmit: (event: FormEvent<HTMLFormElement>) => void; onSuggest: () => void; onGenerate: () => void; onReindex: () => void; onRefreshDocs: () => void; onAdd: (id: string) => void }) {
  const retrievalMode = results.some((result) => result.retrievalMode === 'hybrid') ? 'HYBRID SEARCH' : 'BM25 + SYNONYMS';
  return <div className="assistant-panel"><div className="assistant-intro"><div className="assistant-icon"><Sparkles size={16} /></div><div><strong>Find blocks or build a graph</strong><span>Search indexed Manim guidance and registry blocks, or ask the configured model to add a validated graph.</span></div><span className="retrieval-badge">{retrievalMode}</span></div><form className="assistant-form" onSubmit={(event) => void onSubmit(event)}><input value={query} onChange={(event) => setQuery(event.target.value)} placeholder="e.g. graph a parabola, move a dot, gravity…" /><button type="submit" disabled={loading || !query.trim()}>{loading ? <LoaderCircle className="spin" size={15} /> : <Search size={14} />} Search registry</button><button type="button" className="button button-quiet compact" disabled={loading || !query.trim()} onClick={onSuggest}><Sparkles size={14} /> Suggest animations</button><button type="button" className="button button-compile compact" disabled={!generationEnabled || generating || !query.trim()} onClick={onGenerate}>{generating ? <LoaderCircle className="spin" size={15} /> : <Sparkles size={14} />} Generate graph</button>{semanticConfigured && <button type="button" className="button button-quiet compact" disabled={reindexing} onClick={onReindex}>{reindexing ? <LoaderCircle className="spin" size={15} /> : <Activity size={14} />} {reindexing ? 'Indexing' : 'Build search index'}</button>}<button type="button" className="button button-quiet compact" disabled={reindexing} onClick={onRefreshDocs}>{reindexing ? <LoaderCircle className="spin" size={15} /> : <Activity size={14} />} {reindexing ? 'Fetching docs' : 'Refresh Manim docs'}</button></form><div className="assistant-note"><AlertCircle size={13} /> {generationEnabled ? 'Generation sends your prompt, current graph parameters, timeline, and retrieved documentation evidence to the configured LLM provider. Generated additions are validated before they reach the canvas.' : 'Graph generation is disabled. Configure OpenAI credentials and a model, sign in to the Codex CLI, or configure a local Ollama model on the API server; indexed search works locally.'}</div>{semanticConfigured && <div className="assistant-note"><AlertCircle size={13} /> Semantic search sends each query to the embedding provider. Building the index or refreshing Manim docs can send indexed text to that provider.</div>}{results.length > 0 && <div className="search-results">{results.map((result) => <button key={result.component.id} onClick={() => onAdd(result.component.id)}><span className={`library-item-icon accent-${result.component.category.toLowerCase()}`}><Shapes size={14} /></span><span><strong>{result.component.name}</strong><small>{result.component.description}</small>{result.evidence[0] && <small className="source-citation" title={`${result.evidence[0].sourceUrl} · ${result.evidence[0].sourceVersion}`}>Source: {result.evidence[0].sourceTitle}</small>}</span><em>{result.matchKind === 'dependency' ? 'Input' : result.matchKind === 'companion' ? 'Companion' : result.score.toFixed(2)}</em><Plus size={13} /></button>)}</div>}</div>;
}

function LogsPanel({ text, job, findings, onCancel, onIssue, onMathField }: { text: string; job: Awaited<ReturnType<typeof api.render>> | null; findings?: MathFinding[]; onCancel: () => void; onIssue?: (issue: ValidationIssue) => void; onMathField: (nodeId: string, parameter: string) => void }) {
  return <div className="logs-panel"><div className="logs-header"><span><Terminal size={14} /> RENDER CONSOLE</span>{job && <span className={`job-chip job-${job.status}`}>{renderStageLabel(job)}{job.message ? ` · ${job.message}` : ''}</span>}{(job?.status === 'queued' || job?.status === 'running') && <button className="text-button danger-text" onClick={onCancel}>Cancel job</button>}</div><MathReport findings={findings} onSelect={onMathField} /><EditorIssues issues={job?.diagnostics ?? []} onIssue={onIssue} /><pre>{text}</pre></div>;
}

function App() { return <ReactFlowProvider><StudioWorkspace /></ReactFlowProvider>; }

// Named hooks imported below keep App's top-level component easy to scan.
import { useQueries as useTanstackQueries, useQuery as useTanstackQuery } from '@tanstack/react-query';

export default App;
