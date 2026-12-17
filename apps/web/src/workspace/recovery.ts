import { newDraftKey, projectDraftKey, type WorkspaceDraft } from '../drafts';
import type { ComponentDefinition, ProjectAsset, ProjectDocument } from '../types';
import { makeStarterGraph, projectFromApi } from './projectDocuments';

export type WorkspaceRecoveryMessage = { kind: 'error' | 'success'; text: string };

export type WorkspaceLoadDependencies = {
  projects?: ProjectDocument[];
  loadProject: (project: ProjectDocument) => void;
  setProjectState: (patch: { project?: ProjectDocument | null; dirty?: boolean }) => void;
  getLoadedProject: () => ProjectDocument | null;
  writeDraft: (draft: WorkspaceDraft) => boolean;
  deleteDraft: (key: string) => void;
  setActiveDraft: (key: string | null) => void;
  newId: () => string;
};

export type RestoredDraftResult = {
  draft: WorkspaceDraft;
  loadedProject: ProjectDocument | null;
  recoveryMessage: string | null;
};

export function restoreWorkspaceDraftWithDeps(
  original: WorkspaceDraft,
  deps: WorkspaceLoadDependencies,
): RestoredDraftResult {
  const missingProject = Boolean(
    original.projectId && deps.projects && !deps.projects.some((project) => project.id === original.projectId),
  );
  let draft = original;
  if (missingProject) {
    const id = deps.newId();
    draft = {
      ...original,
      key: newDraftKey(id),
      projectId: null,
      dirty: true,
      project: { ...original.project, id, assets: [] },
    };
  }
  deps.loadProject(draft.project);
  if (missingProject) {
    if (deps.writeDraft(draft)) {
      deps.setActiveDraft(draft.key);
      deps.deleteDraft(original.key);
    }
  } else {
    deps.setActiveDraft(draft.key);
  }
  const loadedProject = deps.getLoadedProject();
  if (!draft.projectId) deps.setProjectState({ project: null, dirty: draft.dirty });
  else deps.setProjectState({ dirty: draft.dirty });
  const recoveryMessage = missingProject
    ? `Recovered ${draft.projectName} as an unsaved copy. Save to add it to your library.${original.project.assets?.length ? ' Upload the original asset files after saving.' : ''}`
    : null;
  return { draft, loadedProject, recoveryMessage };
}

export type BootWorkspaceResult = {
  activeDraftKey: string | null;
  latestProject: ProjectDocument | null;
  projectName: string;
  message: WorkspaceRecoveryMessage | null;
};

export function bootWorkspaceWithRecovery(options: {
  components: ComponentDefinition[];
  projects: ProjectDocument[];
  selectedDraftKey: string | null;
  selectedDraft: WorkspaceDraft | null;
  restoreDraft: (draft: WorkspaceDraft) => RestoredDraftResult;
  loadProject: (project: ProjectDocument) => void;
  setProjectState: (patch: { project?: ProjectDocument | null; dirty?: boolean }) => void;
  deleteDraft: (key: string) => void;
  setActiveDraft: (key: string | null) => void;
  newId: () => string;
}): BootWorkspaceResult {
  const {
    components,
    projects,
    selectedDraftKey,
    selectedDraft,
    restoreDraft,
    loadProject,
    setProjectState,
    deleteDraft,
    setActiveDraft,
    newId,
  } = options;

  const openStarter = (): { key: string; starter: ProjectDocument } => {
    const starter = makeStarterGraph(components);
    const key = newDraftKey(newId());
    loadProject(starter);
    setActiveDraft(key);
    setProjectState({ project: null, dirty: false });
    return { key, starter };
  };

  const openFallbackProjectOrStarter = (reasonPrefix: string): BootWorkspaceResult => {
    if (projects.length) {
      const selected = projects.find((project) => projectDraftKey(project.id) === selectedDraftKey);
      const opened = projectFromApi(selected ?? projects[0]);
      const key = projectDraftKey(opened.id);
      try {
        loadProject(opened);
        setActiveDraft(key);
        return {
          activeDraftKey: key,
          latestProject: opened,
          projectName: opened.name,
          message: { kind: 'error', text: reasonPrefix },
        };
      } catch {
        // Fall through to starter graph if the saved project also fails to load.
      }
    }
    try {
      const { key, starter } = openStarter();
      return {
        activeDraftKey: key,
        latestProject: starter,
        projectName: starter.name,
        message: { kind: 'error', text: reasonPrefix },
      };
    } catch {
      return {
        activeDraftKey: null,
        latestProject: null,
        projectName: 'Untitled Scene',
        message: { kind: 'error', text: reasonPrefix },
      };
    }
  };

  if (selectedDraft) {
    try {
      const restored = restoreDraft(selectedDraft);
      return {
        activeDraftKey: restored.draft.key,
        latestProject: restored.loadedProject,
        projectName: restored.draft.projectName,
        message: restored.recoveryMessage ? { kind: 'success', text: restored.recoveryMessage } : null,
      };
    } catch (error) {
      deleteDraft(selectedDraft.key);
      setActiveDraft(null);
      const reason = error instanceof Error ? error.message : 'The saved draft could not be loaded.';
      return openFallbackProjectOrStarter(`Discarded corrupt draft "${selectedDraft.projectName}": ${reason}`);
    }
  }

  if (projects.length) {
    const selected = projects.find((project) => projectDraftKey(project.id) === selectedDraftKey);
    const opened = projectFromApi(selected ?? projects[0]);
    const key = projectDraftKey(opened.id);
    try {
      loadProject(opened);
      setActiveDraft(key);
      return {
        activeDraftKey: key,
        latestProject: opened,
        projectName: opened.name,
        message: null,
      };
    } catch (error) {
      const reason = error instanceof Error ? error.message : 'Could not open project.';
      try {
        const { key: starterKey, starter } = openStarter();
        return {
          activeDraftKey: starterKey,
          latestProject: starter,
          projectName: starter.name,
          message: { kind: 'error', text: `Could not open "${opened.name}": ${reason}` },
        };
      } catch {
        return {
          activeDraftKey: null,
          latestProject: null,
          projectName: 'Untitled Scene',
          message: { kind: 'error', text: `Could not open "${opened.name}": ${reason}` },
        };
      }
    }
  }

  try {
    const { key, starter } = openStarter();
    return {
      activeDraftKey: key,
      latestProject: starter,
      projectName: starter.name,
      message: null,
    };
  } catch (error) {
    const reason = error instanceof Error ? error.message : 'Could not initialize starter scene.';
    return {
      activeDraftKey: null,
      latestProject: null,
      projectName: 'Untitled Scene',
      message: { kind: 'error', text: reason },
    };
  }
}

export type OpenProjectResult = {
  loaded: boolean;
  activeDraftKey?: string;
  latestProject?: ProjectDocument | null;
  projectName?: string;
  assets?: ProjectAsset[];
  message: WorkspaceRecoveryMessage;
};

export function openProjectWithRecovery(
  id: string,
  options: {
    projects?: ProjectDocument[];
    readDraft: (key: string) => WorkspaceDraft | null;
    restoreDraft: (draft: WorkspaceDraft) => RestoredDraftResult;
    loadProject: (project: ProjectDocument) => void;
    setProjectState: (patch: { project?: ProjectDocument | null; dirty?: boolean }) => void;
    deleteDraft: (key: string) => void;
    setActiveDraft: (key: string | null) => void;
  },
): OpenProjectResult | null {
  const { projects, readDraft, restoreDraft, loadProject, setProjectState, deleteDraft, setActiveDraft } = options;
  if (id.startsWith('draft:')) {
    const key = decodeURIComponent(id.slice('draft:'.length));
    const draft = readDraft(key);
    if (!draft) return null;
    try {
      const restored = restoreDraft(draft);
      return {
        loaded: true,
        activeDraftKey: restored.draft.key,
        latestProject: restored.loadedProject,
        projectName: restored.draft.projectName,
        assets: restored.loadedProject?.assets ?? [],
        message: { kind: 'success', text: restored.recoveryMessage ?? `Recovered ${draft.projectName}.` },
      };
    } catch (error) {
      deleteDraft(key);
      const reason = error instanceof Error ? error.message : 'The draft could not be loaded.';
      return {
        loaded: false,
        message: { kind: 'error', text: `Discarded corrupt draft "${draft.projectName}": ${reason}` },
      };
    }
  }

  const opened = projects?.find((item) => item.id === id);
  if (!opened) return null;
  const key = projectDraftKey(opened.id);
  const draft = readDraft(key);
  if (draft) {
    try {
      loadProject(draft.project);
      setActiveDraft(key);
      setProjectState({ dirty: draft.dirty });
      return {
        loaded: true,
        activeDraftKey: key,
        latestProject: draft.project,
        projectName: draft.project.name,
        assets: draft.project.assets ?? [],
        message: { kind: 'success', text: `Recovered unsaved changes in ${opened.name}.` },
      };
    } catch (draftError) {
      deleteDraft(key);
      const reason = draftError instanceof Error ? draftError.message : 'The saved draft could not be loaded.';
      try {
        loadProject(opened);
        setActiveDraft(key);
        return {
          loaded: true,
          activeDraftKey: key,
          latestProject: opened,
          projectName: opened.name,
          assets: opened.assets ?? [],
          message: { kind: 'error', text: `Discarded corrupt draft for "${opened.name}" and opened the saved version: ${reason}` },
        };
      } catch (projectError) {
        return {
          loaded: false,
          message: {
            kind: 'error',
            text: projectError instanceof Error ? projectError.message : `Could not open "${opened.name}".`,
          },
        };
      }
    }
  }

  try {
    loadProject(opened);
    setActiveDraft(key);
    return {
      loaded: true,
      activeDraftKey: key,
      latestProject: opened,
      projectName: opened.name,
      assets: opened.assets ?? [],
      message: { kind: 'success', text: `Opened ${opened.name}.` },
    };
  } catch (error) {
    return {
      loaded: false,
      message: {
        kind: 'error',
        text: error instanceof Error ? error.message : `Could not open "${opened.name}".`,
      },
    };
  }
}
