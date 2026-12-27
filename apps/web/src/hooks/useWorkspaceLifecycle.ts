import { useCallback, useEffect, useLayoutEffect, useRef, useState, type ChangeEvent } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { api, ApiError, browserAccountId, browserWorkspace } from '../api';
import {
  activeDraftKey as getActiveDraftKey,
  deleteWorkspaceDraft,
  invalidateWorkspaceDraftIndex,
  listWorkspaceDraftSummaries,
  newDraftKey,
  projectDraftKey,
  readWorkspaceDraft,
  setActiveDraftKey,
  writeWorkspaceDraft,
  type WorkspaceDraft,
  type WorkspaceDraftSummary,
} from '../drafts';
import { macroGraph } from '../macros';
import { toProjectDocument, useStudio } from '../store';
import type { ProjectAsset, ProjectDocument, SavedGraphComponentSummary } from '../types';
import { projectSavedMessage } from '../workspaceLabels';
import { pruneDeletedAssetClips } from '../workspace/audioClips';
import {
  makeEmptyProject,
  portableAssetFile,
  projectFromApi,
  sceneIdForDraft,
  type PendingProjectAsset,
} from '../workspace/projectDocuments';
import { exportPortableProject, prepareImportedProject } from '../workspace/projectTransfer';
import {
  queryKeys,
  useStudioQueryAssets,
  useStudioQueryComponents,
  useStudioQueryExamples,
  useStudioQueryProjects,
  useStudioQuerySavedComponents,
} from '../workspace/queries';
import {
  bootWorkspaceWithRecovery,
  openProjectWithRecovery,
  restoreWorkspaceDraftWithDeps,
  sameWork,
  type RestoredDraftResult,
} from '../workspace/recovery';
import type { BusyAction, DockTab, WorkspaceMessage } from '../workspace/types';
import { createParabolaLessonForExample, type ParabolaLesson } from './useParabolaLesson';

export type SaveTemplatePayload = {
  name: string;
  description: string;
  tags: string;
};

export function useWorkspaceLifecycle({
  busy,
  setBusy,
  setMessage,
  setDockTab,
  setPlayheadTime,
  onResetPreviewForExample,
  setParabolaLesson,
}: {
  busy: BusyAction;
  setBusy: (action: BusyAction) => void;
  setMessage: (message: WorkspaceMessage | null) => void;
  setDockTab: (tab: DockTab) => void;
  setPlayheadTime: (time: number) => void;
  onResetPreviewForExample: () => void;
  setParabolaLesson: (lesson: ParabolaLesson | null) => void;
}) {
  const queryClient = useQueryClient();
  const componentsQuery = useStudioQueryComponents();
  const projectsQuery = useStudioQueryProjects();
  const examplesQuery = useStudioQueryExamples();
  const savedComponentsQuery = useStudioQuerySavedComponents();

  const nodes = useStudio((state) => state.nodes);
  const edges = useStudio((state) => state.edges);
  const timeline = useStudio((state) => state.timeline);
  const audioTracks = useStudio((state) => state.audioTracks);
  const chapters = useStudio((state) => state.chapters);
  const scene = useStudio((state) => state.scene);
  const currentProject = useStudio((state) => state.project);
  const dirty = useStudio((state) => state.dirty);
  const activeSceneId = useStudio((state) => state.project?.activeSceneId ?? '');
  const setComponents = useStudio((state) => state.setComponents);
  const setSelectedNodeId = useStudio((state) => state.setSelectedNodeId);
  const loadProject = useStudio((state) => state.loadProject);
  const selectScene = useStudio((state) => state.selectScene);
  const markSaved = useStudio((state) => state.markSaved);

  const assetsQuery = useStudioQueryAssets(currentProject?.id);
  const assets: ProjectAsset[] = currentProject?.id ? (assetsQuery.data ?? currentProject.assets ?? []) : [];

  const [projectName, setProjectNameState] = useState('Circle transformation');
  const projectNameRef = useRef(projectName);
  useLayoutEffect(() => {
    projectNameRef.current = projectName;
  }, [projectName]);
  const setProjectName = useCallback((name: string) => {
    projectNameRef.current = name;
    setProjectNameState(name);
  }, []);

  const [activeDraftKey, setActiveDraftKeyState] = useState<string | null>(null);
  const activeDraftKeyRef = useRef<string | null>(null);
  const setActiveDraftTracking = useCallback((key: string | null) => {
    activeDraftKeyRef.current = key;
    setActiveDraftKeyState(key);
  }, []);

  const [latestDraftProject, setLatestDraftProjectState] = useState<ProjectDocument | null>(null);
  const latestDraftProjectRef = useRef<ProjectDocument | null>(null);
  const setLatestDraftProject = useCallback((project: ProjectDocument | null) => {
    latestDraftProjectRef.current = project;
    setLatestDraftProjectState(project);
  }, []);

  const [recoverableDrafts, setRecoverableDrafts] = useState<WorkspaceDraftSummary[]>([]);
  const [pendingImportAssets, setPendingImportAssets] = useState<PendingProjectAsset[]>([]);
  const [assetUploading, setAssetUploading] = useState(false);
  const [openingExample, setOpeningExample] = useState(false);
  const [savingTemplate, setSavingTemplate] = useState(false);
  const [saveTemplateOpen, setSaveTemplateOpen] = useState(false);
  const [booted, setBooted] = useState(false);
  const [bootError, setBootError] = useState<string | null>(null);
  const [bootAttempt, setBootAttempt] = useState(0);
  const retryBoot = () => { setBootError(null); setBootAttempt((value) => value + 1); };
  const navigation = useRef<AbortController | null>(null);
  useLayoutEffect(() => () => navigation.current?.abort(), []);

  const startNavigation = useCallback(() => {
    navigation.current?.abort();
    const controller = new AbortController();
    navigation.current = controller;
    const account = browserAccountId();
    const current = () => !controller.signal.aborted && account === browserAccountId();
    const assertCurrent = () => {
      if (!current()) throw new DOMException('Project selection changed.', 'AbortError');
    };
    return { controller, current, assertCurrent, readProject: (id: string) => api.project(id, controller.signal) };
  }, []);

  const refreshDraftsCache = useCallback(() => setRecoverableDrafts(listWorkspaceDraftSummaries()), []);
  useEffect(() => {
    const onStorage = (event: StorageEvent) => {
      if (invalidateWorkspaceDraftIndex(event)) refreshDraftsCache();
    };
    window.addEventListener('storage', onStorage);
    return () => window.removeEventListener('storage', onStorage);
  }, [refreshDraftsCache]);

  const persistCurrentDraft = useCallback(() => {
    const key = activeDraftKeyRef.current;
    if (!key) return;
    const state = useStudio.getState();
    const name = projectNameRef.current;
    if (state.project && !state.dirty && state.project.name === name) {
      deleteWorkspaceDraft(key);
      setActiveDraftKey(key);
      setLatestDraftProject(state.project);
      refreshDraftsCache();
      return;
    }

    const document = toProjectDocument(state, name, state.project ?? latestDraftProjectRef.current);
    setLatestDraftProject(document);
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
      refreshDraftsCache();
    }
  }, [refreshDraftsCache, setLatestDraftProject]);

  const restoreDraft = useCallback((original: WorkspaceDraft): RestoredDraftResult => {
    const restored = restoreWorkspaceDraftWithDeps(original, {
      projects: projectsQuery.data,
      loadProject,
      setProjectState: (patch) => useStudio.setState(patch),
      getLoadedProject: () => useStudio.getState().project,
      writeDraft: writeWorkspaceDraft,
      deleteDraft: deleteWorkspaceDraft,
      setActiveDraft: setActiveDraftKey,
      newId: () => crypto.randomUUID(),
    });
    setActiveDraftTracking(restored.draft.key);
    setLatestDraftProject(restored.loadedProject);
    setProjectName(restored.draft.projectName);
    return restored;
  }, [loadProject, projectsQuery.data, setActiveDraftTracking, setLatestDraftProject, setProjectName]);

  // Keep store component catalog synced with TanStack Query.
  useEffect(() => {
    if (componentsQuery.data) setComponents(componentsQuery.data);
  }, [componentsQuery.data, setComponents]);

  // Keep store project.assets synced when TanStack Query refreshes project assets.
  useEffect(() => {
    const projectId = currentProject?.id;
    const nextAssets = assetsQuery.data;
    if (!projectId || !nextAssets) return;
    useStudio.setState((state) => (
      state.project?.id === projectId && state.project.assets !== nextAssets
        ? { project: { ...state.project, assets: nextAssets } }
        : {}
    ));
  }, [assetsQuery.data, currentProject?.id]);

  // Boot the workspace once components and projects have loaded.
  useEffect(() => {
    if (booted || !componentsQuery.data || !projectsQuery.data) return;
    const request = startNavigation();
    const components = componentsQuery.data;
    const projects = projectsQuery.data;
    // Defer side effects past StrictMode's initial effect replay.
    void Promise.resolve().then(async () => {
      if (!request.current()) return;
      const selectedDraftKey = getActiveDraftKey();
      const result = await bootWorkspaceWithRecovery({
        ...request, components, projects, selectedDraftKey,
        selectedDraft: selectedDraftKey ? readWorkspaceDraft(selectedDraftKey) : null,
        restoreDraft, loadProject,
        setProjectState: (patch) => useStudio.setState(patch),
        deleteDraft: deleteWorkspaceDraft, setActiveDraft: setActiveDraftKey, newId: () => crypto.randomUUID(),
      });
      if (!request.current()) return;
      setActiveDraftTracking(result.activeDraftKey);
      setLatestDraftProject(result.latestProject);
      setProjectName(result.projectName);
      if (result.message) setMessage(result.message);
      refreshDraftsCache();
      setBootError(null);
      setBooted(true);
    }).catch((error: unknown) => {
      if (request.current()) setBootError(error instanceof Error ? error.message : 'Could not read the saved project.');
    });
    return () => request.controller.abort();
  }, [
    booted, bootAttempt, startNavigation,
    componentsQuery.data,
    loadProject,
    projectsQuery.data,
    refreshDraftsCache,
    restoreDraft,
    setActiveDraftTracking,
    setLatestDraftProject,
    setMessage,
    setProjectName,
  ]);

  // Autosave drafts on edits and flush on pagehide.
  useEffect(() => {
    if (!booted) return;
    const timeout = window.setTimeout(persistCurrentDraft, 250);
    return () => window.clearTimeout(timeout);
  }, [booted, nodes, edges, timeline, audioTracks, chapters, scene, currentProject, dirty, projectName, persistCurrentDraft]);

  useEffect(() => {
    const flushDraft = () => persistCurrentDraft();
    window.addEventListener('pagehide', flushDraft);
    return () => window.removeEventListener('pagehide', flushDraft);
  }, [persistCurrentDraft]);

  const currentSceneId = activeSceneId || sceneIdForDraft(latestDraftProject, activeDraftKey);

  const saveAgain = useRef<(overwrite: boolean) => void>(() => undefined);
  const write = useCallback(async (overwrite: boolean): Promise<boolean> => {
    navigation.current?.abort();
    setBusy('save');
    setMessage(null);
    let projectPersisted = false;
    const importingAssetCount = pendingImportAssets.length;
    try {
      const state = useStudio.getState();
      const name = projectNameRef.current;
      const document = toProjectDocument(state, name, state.project ?? latestDraftProjectRef.current);
      // Work goes on while a save is on its way. What changed since is kept and still counts as unsaved.
      const settle = (stored: ProjectDocument) => {
        const current = useStudio.getState();
        if (current.project && current.project.activeSceneId !== state.project?.activeSceneId) {
          useStudio.setState({ project: { ...current.project, savedAt: stored.savedAt } });
        } else {
          markSaved(stored);
          if (!sameWork(current, state)) useStudio.setState({ dirty: true });
        }
        if (projectNameRef.current === name) setProjectName(stored.name);
      };
      let saved = state.project
        ? await api.updateProject(document, overwrite)
        : await api.createProject(document);
      projectPersisted = true;
      settle(saved);
      queryClient.setQueryData(queryKeys.projectAssets(saved.id), saved.assets ?? []);
      if (pendingImportAssets.length) {
        setAssetUploading(true);
        for (const staged of pendingImportAssets) {
          await api.uploadAsset(saved.id, portableAssetFile(staged));
          setPendingImportAssets((items) => items.filter((item) => item.localId !== staged.localId));
        }
        saved = await api.project(saved.id);
        setAssetUploading(false);
      }
      settle(saved);
      queryClient.setQueryData(queryKeys.projectAssets(saved.id), saved.assets ?? []);
      const savedDraftKey = projectDraftKey(saved.id);
      if (activeDraftKeyRef.current && activeDraftKeyRef.current !== savedDraftKey) {
        deleteWorkspaceDraft(activeDraftKeyRef.current);
      }
      setActiveDraftTracking(savedDraftKey);
      setLatestDraftProject(saved);
      setActiveDraftKey(savedDraftKey);
      deleteWorkspaceDraft(savedDraftKey);
      refreshDraftsCache();
      await queryClient.invalidateQueries({ queryKey: queryKeys.projects });
      setMessage({ kind: 'success', text: projectSavedMessage(browserWorkspace(), importingAssetCount) });
      return true;
    } catch (error) {
      if (projectPersisted) void queryClient.invalidateQueries({ queryKey: queryKeys.projects });
      if (!projectPersisted && error instanceof ApiError && error.status === 409) {
        setMessage({
          kind: 'error',
          text: 'This project was saved in another window. Nothing was overwritten. Export yours to keep both.',
          action: { label: 'Replace it with mine', run: () => saveAgain.current(true) },
        });
        return false;
      }
      setMessage({
        kind: 'error',
        text: projectPersisted
          ? 'Project saved, but some imported assets could not be uploaded. Save again to retry.'
          : error instanceof Error ? error.message : 'Could not save project.',
      });
      return false;
    } finally {
      setAssetUploading(false);
      setBusy(null);
    }
  }, [
    markSaved,
    pendingImportAssets,
    queryClient,
    refreshDraftsCache,
    setActiveDraftTracking,
    setBusy,
    setLatestDraftProject,
    setMessage,
    setProjectName,
  ]);
  // One save at a time: the next one builds on the version the last one stored.
  const lastSave = useRef<Promise<unknown>>(Promise.resolve());
  const store = useCallback((overwrite: boolean): Promise<boolean> => {
    const next = lastSave.current.then(() => write(overwrite));
    lastSave.current = next;
    return next;
  }, [write]);
  const save = useCallback(() => store(false), [store]);
  useLayoutEffect(() => {
    saveAgain.current = (overwrite) => void store(overwrite);
  }, [store]);

  const saveTemplate = useCallback(async (payload: SaveTemplatePayload): Promise<boolean> => {
    setSavingTemplate(true);
    setMessage(null);
    try {
      const state = useStudio.getState();
      const selectedIds = state.nodes.filter((node) => node.selected).map((node) => node.id);
      const includedIds = new Set(
        selectedIds.length ? selectedIds : state.selectedNodeId ? [state.selectedNodeId] : state.nodes.map((node) => node.id),
      );
      const document = toProjectDocument(state, projectNameRef.current);
      const graph = {
        ...document.graph,
        nodes: document.graph.nodes.filter((node) => includedIds.has(node.id)),
        edges: document.graph.edges.filter((edge) => includedIds.has(edge.source) && includedIds.has(edge.target)),
      };
      const saved = await api.createSavedComponent({
        name: payload.name,
        description: payload.description,
        tags: payload.tags.split(',').map((tag) => tag.trim()).filter(Boolean),
        graph,
        timeline: document.timeline.filter((item) => includedIds.has(item.nodeId)),
      });
      await queryClient.invalidateQueries({ queryKey: queryKeys.savedComponents });
      setSaveTemplateOpen(false);
      setMessage({ kind: 'success', text: `Saved “${saved.name}” as a reusable graph. It is now included in component retrieval.` });
      return true;
    } catch (error) {
      setMessage({ kind: 'error', text: error instanceof Error ? error.message : 'Could not save this reusable graph.' });
      return false;
    } finally {
      setSavingTemplate(false);
    }
  }, [queryClient, setMessage]);

  const saveMacro = useCallback(async (chapterId: string) => {
    const state = useStudio.getState();
    const chapter = state.chapters.find((item) => item.id === chapterId);
    if (!chapter?.macro) return;
    try {
      const document = toProjectDocument(state, projectNameRef.current);
      const saved = await api.createSavedComponent({ name: chapter.name, description: `Reusable block made of ${chapter.nodeIds.length} blocks.`, tags: [], ...macroGraph(chapter, document.graph, document.timeline) });
      await queryClient.invalidateQueries({ queryKey: queryKeys.savedComponents });
      setMessage({ kind: 'success', text: `Saved ${saved.name}. Add it again from Blocks, under Your blocks.` });
    } catch (error) {
      setMessage({ kind: 'error', text: `${chapter.name} is in the scene but was not saved for reuse: ${error instanceof Error ? error.message : 'the server refused it.'}` });
    }
  }, [queryClient, setMessage]);

  const insertTemplate = useCallback(async (summary: SavedGraphComponentSummary) => {
    try {
      const template = await api.savedComponent(summary.id);
      const nodeId = useStudio.getState().insertGraphTemplate(template.graph, template.timeline, template.macro ? { name: template.name, definition: { ...template.macro, sourceId: template.id } } : undefined);
      if (!nodeId) throw new Error('This saved graph has no nodes to insert.');
      if (!template.macro) setSelectedNodeId(nodeId);
      setMessage({ kind: 'success', text: `Inserted “${template.name}” into the current scene.` });
    } catch (error) {
      setMessage({ kind: 'error', text: error instanceof Error ? error.message : 'Could not insert this saved graph.' });
    }
  }, [setMessage, setSelectedNodeId]);

  const removeTemplate = useCallback(async (summary: SavedGraphComponentSummary) => {
    if (!window.confirm(`Delete “${summary.name}” from your saved graph library?`)) return;
    try {
      await api.deleteSavedComponent(summary.id);
      await queryClient.invalidateQueries({ queryKey: queryKeys.savedComponents });
      setMessage({ kind: 'success', text: `Deleted “${summary.name}” from your saved components.` });
    } catch (error) {
      setMessage({ kind: 'error', text: error instanceof Error ? error.message : 'Could not delete this saved graph.' });
    }
  }, [queryClient, setMessage]);

  const createScene = useCallback(async () => {
    navigation.current?.abort();
    setBusy('save');
    setMessage(null);
    try {
      const state = useStudio.getState();
      const draft = toProjectDocument(state, projectNameRef.current, state.project ?? latestDraftProjectRef.current);
      const saved = state.project ? await api.updateProject(draft) : await api.createProject(draft);
      await api.createScene(saved.id, `Scene ${(saved.scenes?.length ?? 1) + 1}`);
      const reopened = await api.project(saved.id);
      const savedDraftKey = projectDraftKey(reopened.id);
      if (activeDraftKeyRef.current && activeDraftKeyRef.current !== savedDraftKey) {
        deleteWorkspaceDraft(activeDraftKeyRef.current);
      }
      setActiveDraftTracking(savedDraftKey);
      setLatestDraftProject(reopened);
      setActiveDraftKey(savedDraftKey);
      deleteWorkspaceDraft(savedDraftKey);
      refreshDraftsCache();
      loadProject(reopened);
      setProjectName(reopened.name);
      await queryClient.invalidateQueries({ queryKey: queryKeys.projects });
      setMessage({ kind: 'success', text: `Created a scene in ${reopened.name}.` });
    } catch (error) {
      setMessage({ kind: 'error', text: error instanceof Error ? error.message : 'Could not create a scene.' });
    } finally {
      setBusy(null);
    }
  }, [
    loadProject,
    queryClient,
    refreshDraftsCache,
    setActiveDraftTracking,
    setBusy,
    setLatestDraftProject,
    setMessage,
    setProjectName,
  ]);

  const registerProjectAsset = useCallback((asset: ProjectAsset) => {
    const projectId = useStudio.getState().project?.id;
    if (!projectId) return;
    const previous = queryClient.getQueryData<ProjectAsset[]>(queryKeys.projectAssets(projectId))
      ?? useStudio.getState().project?.assets
      ?? [];
    const nextAssets = previous.some((item) => item.id === asset.id) ? previous : [...previous, asset];
    queryClient.setQueryData(queryKeys.projectAssets(projectId), nextAssets);
    useStudio.setState((state) => (
      state.project?.id === projectId ? { project: { ...state.project, assets: nextAssets } } : {}
    ));
    void queryClient.invalidateQueries({ queryKey: queryKeys.accountStorage });
  }, [queryClient]);

  const uploadAsset = useCallback(async (file: File) => {
    const projectId = useStudio.getState().project?.id;
    if (!projectId) {
      setMessage({ kind: 'error', text: 'Save the project before uploading assets.' });
      return;
    }
    setAssetUploading(true);
    try {
      const uploaded = await api.uploadAsset(projectId, file);
      const previous = queryClient.getQueryData<ProjectAsset[]>(queryKeys.projectAssets(projectId))
        ?? useStudio.getState().project?.assets
        ?? [];
      const nextAssets = [...previous, uploaded];
      queryClient.setQueryData(queryKeys.projectAssets(projectId), nextAssets);
      useStudio.setState((state) => (
        state.project?.id === projectId ? { project: { ...state.project, assets: nextAssets } } : {}
      ));
      setMessage({ kind: 'success', text: `Uploaded ${uploaded.name}.` });
      void queryClient.invalidateQueries({ queryKey: queryKeys.accountStorage });
    } catch (error) {
      setMessage({ kind: 'error', text: error instanceof Error ? error.message : 'Asset upload failed.' });
    } finally {
      setAssetUploading(false);
    }
  }, [queryClient, setMessage]);

  const deleteAsset = useCallback(async (assetId: string) => {
    const projectId = useStudio.getState().project?.id;
    if (!projectId) return;
    try {
      await api.deleteAsset(projectId, assetId);
      const previous = queryClient.getQueryData<ProjectAsset[]>(queryKeys.projectAssets(projectId))
        ?? useStudio.getState().project?.assets
        ?? [];
      const nextAssets = previous.filter((asset) => asset.id !== assetId);
      queryClient.setQueryData(queryKeys.projectAssets(projectId), nextAssets);
      // Clips that played the deleted file would fail the next render, so they leave the scenes and the history too.
      let prunedClips = 0;
      useStudio.setState((state) => {
        if (state.project?.id !== projectId) return {};
        const withAssets = { ...state, project: { ...state.project, assets: nextAssets } };
        const { removed, patch } = pruneDeletedAssetClips(withAssets, assetId);
        prunedClips = removed;
        return { project: withAssets.project, ...patch, ...(removed ? { dirty: true } : {}) };
      });
      setMessage({
        kind: 'success',
        text: prunedClips
          ? `Asset removed from the project, with ${prunedClips} audio clip${prunedClips === 1 ? '' : 's'} that played it.`
          : 'Asset removed from the project.',
      });
      void queryClient.invalidateQueries({ queryKey: queryKeys.accountStorage });
    } catch (error) {
      setMessage({ kind: 'error', text: error instanceof Error ? error.message : 'Asset deletion failed.' });
    }
  }, [queryClient, setMessage]);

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
    useStudio.setState({
      project: { ...project, scenes: project.scenes.map((item) => item.id === current.id ? { ...item, name } : item) },
    });
    if (await save()) setMessage({ kind: 'success', text: `Renamed the scene to ${name}.` });
  }, [busy, save, setMessage]);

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
  }, [busy, persistCurrentDraft, save, selectScene, setMessage]);

  const switchScene = useCallback((sceneId: string) => {
    navigation.current?.abort();
    persistCurrentDraft();
    selectScene(sceneId);
    setBusy(null);
    setMessage({ kind: 'success', text: 'Scene switched. Save the project to persist the selection.' });
  }, [persistCurrentDraft, selectScene, setBusy, setMessage]);

  const newProject = useCallback(() => {
    navigation.current?.abort();
    persistCurrentDraft();
    const empty = makeEmptyProject();
    const draftKey = newDraftKey(crypto.randomUUID());
    setActiveDraftTracking(draftKey);
    setLatestDraftProject(empty);
    setActiveDraftKey(draftKey);
    loadProject(empty);
    useStudio.setState({ project: null, dirty: false });
    setPendingImportAssets([]);
    setProjectName('Untitled Scene');
    setBusy(null);
    setMessage(null);
  }, [loadProject, persistCurrentDraft, setActiveDraftTracking, setBusy, setLatestDraftProject, setMessage, setProjectName]);

  const deleteCurrentProject = useCallback(async () => {
    const project = useStudio.getState().project;
    if (!project || busy) return;
    if (!window.confirm(`Delete “${project.name}” from your library? Its scenes and uploaded assets are removed. Its rendered MP4s stay under Storage in the History tab until you delete them. This cannot be undone.`)) {
      return;
    }
    navigation.current?.abort();
    setBusy('save');
    setMessage(null);
    try {
      await api.deleteProject(project.id);
      deleteWorkspaceDraft(projectDraftKey(project.id));
      const empty = makeEmptyProject();
      const draftKey = newDraftKey(crypto.randomUUID());
      setActiveDraftTracking(draftKey);
      setLatestDraftProject(empty);
      setActiveDraftKey(draftKey);
      loadProject(empty);
      useStudio.setState({ project: null, dirty: false });
      setPendingImportAssets([]);
      setProjectName('Untitled Scene');
      refreshDraftsCache();
      await queryClient.invalidateQueries({ queryKey: queryKeys.projects });
      void queryClient.invalidateQueries({ queryKey: queryKeys.accountStorage });
      setMessage({ kind: 'success', text: `Deleted ${project.name}.` });
    } catch (error) {
      setMessage({ kind: 'error', text: error instanceof Error ? error.message : 'Could not delete the project.' });
    } finally {
      setBusy(null);
    }
  }, [
    busy,
    loadProject,
    queryClient,
    refreshDraftsCache,
    setActiveDraftTracking,
    setBusy,
    setLatestDraftProject,
    setMessage,
    setProjectName,
  ]);

  const openProject = useCallback(async (id: string) => {
    if (!id || busy) return;
    const request = startNavigation();
    persistCurrentDraft();
    const original = useStudio.getState();
    const name = projectNameRef.current;
    const result = await openProjectWithRecovery(id, {
      readProject: request.readProject,
      assertCurrent: () => {
        request.assertCurrent();
        const state = useStudio.getState();
        if (name !== projectNameRef.current || state.project?.id !== original.project?.id ||
            !sameWork(state, original)) {
          throw new Error('The current project changed while loading. Your changes have been kept');
        }
      },
      projects: projectsQuery.data,
      readDraft: readWorkspaceDraft,
      restoreDraft,
      loadProject,
      setProjectState: (patch) => useStudio.setState(patch),
      deleteDraft: deleteWorkspaceDraft,
      setActiveDraft: setActiveDraftKey,
    });
    if (!request.current() || !result) return;
    refreshDraftsCache();
    if (result.loaded) {
      if (result.activeDraftKey !== undefined) setActiveDraftTracking(result.activeDraftKey);
      if (result.latestProject !== undefined) setLatestDraftProject(result.latestProject);
      if (result.projectName !== undefined) setProjectName(result.projectName);
      setPendingImportAssets([]);
    }
    setBusy(null);
    setMessage(result.message);
  }, [
    busy, startNavigation, loadProject,
    persistCurrentDraft,
    projectsQuery.data,
    refreshDraftsCache,
    restoreDraft,
    setActiveDraftTracking,
    setBusy,
    setLatestDraftProject,
    setMessage,
    setProjectName,
  ]);

  const openExample = useCallback(async (exampleId: string) => {
    if (!exampleId || openingExample) return;
    const example = examplesQuery.data?.find((item) => item.id === exampleId);
    if (!example) return;
    navigation.current?.abort();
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
        audioTracks: structuredClone(example.audioTracks ?? []),
        chapters: structuredClone(example.chapters ?? []),
        scenes: [],
        activeSceneId: null,
        assets: [],
        createdAt: now,
        updatedAt: now,
      };
      created = await api.createProject(editableCopy);
      const opened = projectFromApi(created);
      const key = projectDraftKey(opened.id);
      setActiveDraftTracking(key);
      setLatestDraftProject(opened);
      setActiveDraftKey(key);
      loadProject(opened);
      queryClient.setQueryData(queryKeys.projectAssets(opened.id), []);
      setPendingImportAssets([]);
      setProjectName(opened.name);
      setPlayheadTime(0);
      onResetPreviewForExample();
      setDockTab('Timeline');
      setParabolaLesson(createParabolaLessonForExample(example.name, opened));
      await queryClient.invalidateQueries({ queryKey: queryKeys.projects });
      refreshDraftsCache();
      setMessage({ kind: 'success', text: `Opened an editable copy of ${example.name}.` });
    } catch (error) {
      console.error('Could not open the example', error);
      const reason = error instanceof Error ? error.message : 'Could not open the example.';
      if (created) {
        // The copy exists on the server even though the editor could not switch to it; keep it reachable.
        void queryClient.invalidateQueries({ queryKey: queryKeys.projects });
        setMessage({
          kind: 'error',
          text: `Created an editable copy of ${example.name} but could not open it: ${reason} Open it from the Open menu.`,
        });
      } else {
        setMessage({ kind: 'error', text: reason });
      }
    } finally {
      setOpeningExample(false);
    }
  }, [
    examplesQuery.data,
    loadProject,
    onResetPreviewForExample,
    openingExample,
    persistCurrentDraft,
    queryClient,
    refreshDraftsCache,
    setActiveDraftTracking,
    setDockTab,
    setLatestDraftProject,
    setMessage,
    setParabolaLesson,
    setPlayheadTime,
    setProjectName,
  ]);

  const exportProject = useCallback(async () => {
    try {
      const state = useStudio.getState();
      const projectDocument = toProjectDocument(state, projectNameRef.current, state.project ?? latestDraftProjectRef.current);
      const count = await exportPortableProject(projectDocument, currentProject?.id, pendingImportAssets);
      setMessage({ kind: 'success', text: `Exported the project with ${count} embedded asset${count === 1 ? '' : 's'}.` });
    } catch (error) {
      setMessage({ kind: 'error', text: error instanceof Error ? error.message : 'Could not export project.' });
    }
  }, [currentProject?.id, pendingImportAssets, setMessage]);

  const importProject = useCallback(async (event: ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0];
    if (!file) return;
    navigation.current?.abort();
    try {
      const { imported, stagedAssets, hadUnembeddedAssets } = await prepareImportedProject(file);
      persistCurrentDraft();
      const draftKey = newDraftKey(crypto.randomUUID());
      setActiveDraftTracking(draftKey);
      setLatestDraftProject(imported);
      setActiveDraftKey(draftKey);
      loadProject(imported);
      useStudio.setState({ project: null, dirty: true });
      setPendingImportAssets(stagedAssets);
      setProjectName(imported.name);
      setMessage({
        kind: 'success',
        text: stagedAssets.length
          ? `Imported project with ${stagedAssets.length} asset${stagedAssets.length === 1 ? '' : 's'}. Save it to add the project and upload its assets.`
          : hadUnembeddedAssets
            ? 'Imported project metadata. This JSON did not include the asset files, so upload them again after saving.'
            : 'Project imported. Save it to add it to your library.',
      });
    } catch (error) {
      setMessage({ kind: 'error', text: error instanceof Error ? error.message : 'Could not import project.' });
    } finally {
      event.target.value = '';
    }
  }, [loadProject, persistCurrentDraft, setActiveDraftTracking, setLatestDraftProject, setMessage, setProjectName]);

  return {
    booted, bootError, retryBoot,
    openingExample,
    projectName,
    projectNameRef,
    setProjectName,
    activeDraftKey,
    activeDraftKeyRef,
    latestDraftProject,
    latestDraftProjectRef,
    currentSceneId,
    recoverableDrafts,
    assets,
    assetUploading,
    savingTemplate,
    saveTemplateOpen,
    setSaveTemplateOpen,
    componentsQuery,
    projectsQuery,
    examplesQuery,
    savedComponentsQuery,
    persistCurrentDraft,
    save,
    saveTemplate,
    insertTemplate,
    saveMacro,
    removeTemplate,
    createScene,
    registerProjectAsset,
    uploadAsset,
    deleteAsset,
    renameScene,
    deleteScene,
    switchScene,
    newProject,
    deleteCurrentProject,
    openProject,
    openExample,
    exportProject,
    importProject,
  };
}
