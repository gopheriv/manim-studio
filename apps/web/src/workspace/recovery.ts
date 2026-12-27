import { newDraftKey, projectDraftKey, type WorkspaceDraft } from '../drafts';
import type { ComponentDefinition, ProjectAsset, ProjectDocument, ProjectSummary, StudioEdge, StudioNode } from '../types';
import { makeStarterGraph } from './projectDocuments';

export type WorkspaceRecoveryMessage = { kind: 'error' | 'success'; text: string };

export type WorkspaceLoadDependencies = {
  projects?: Pick<ProjectSummary, 'id' | 'name'>[];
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

// A picker row is never a project document. Fetch only the selected document, and
// check the navigation/account again after the network boundary, before touching the store.
type ProjectReader = {
  readProject: (id: string) => Promise<ProjectDocument>;
  assertCurrent: () => void;
};

export async function bootWorkspaceWithRecovery(options: ProjectReader & {
  components: ComponentDefinition[];
  projects: Pick<ProjectSummary, 'id' | 'name'>[];
  selectedDraftKey: string | null;
  selectedDraft: WorkspaceDraft | null;
  restoreDraft: (draft: WorkspaceDraft) => RestoredDraftResult;
  loadProject: (project: ProjectDocument) => void;
  setProjectState: (patch: { project?: ProjectDocument | null; dirty?: boolean }) => void;
  deleteDraft: (key: string) => void;
  setActiveDraft: (key: string | null) => void;
  newId: () => string;
}): Promise<BootWorkspaceResult> {
  const { components, projects, selectedDraftKey, selectedDraft, restoreDraft, loadProject,
    setProjectState, deleteDraft, setActiveDraft, newId, readProject, assertCurrent } = options;
  assertCurrent();
  let message: WorkspaceRecoveryMessage | null = null;
  if (selectedDraft) {
    try {
      const restored = restoreDraft(selectedDraft);
      return {
        activeDraftKey: restored.draft.key, latestProject: restored.loadedProject,
        projectName: restored.draft.projectName,
        message: restored.recoveryMessage ? { kind: 'success', text: restored.recoveryMessage } : null,
      };
    } catch (error) {
      deleteDraft(selectedDraft.key);
      // Keep the last selection until a replacement really opens. A transient network
      // error must not silently replace a saved project with a new blank workspace.
      const reason = error instanceof Error ? error.message : 'The saved draft could not be loaded.';
      message = { kind: 'error', text: `Discarded corrupt draft "${selectedDraft.projectName}": ${reason}` };
    }
  }
  const selected = projects.find((row) => projectDraftKey(row.id) === selectedDraftKey) ?? projects[0];
  if (selected) {
    const opened = await readProject(selected.id);
    assertCurrent();
    try {
      loadProject(opened);
      const key = projectDraftKey(opened.id);
      setActiveDraft(key);
      return { activeDraftKey: key, latestProject: opened, projectName: opened.name, message };
    } catch (error) {
      const reason = error instanceof Error ? error.message : 'Could not open project.';
      message ??= { kind: 'error', text: `Could not open "${selected.name}": ${reason}` };
    }
  }
  try {
    const starter = makeStarterGraph(components);
    const key = newDraftKey(newId());
    loadProject(starter);
    setProjectState({ project: null, dirty: false });
    setActiveDraft(key);
    return { activeDraftKey: key, latestProject: starter, projectName: starter.name, message };
  } catch (error) {
    return { activeDraftKey: null, latestProject: null, projectName: 'Untitled Scene',
      message: message ?? { kind: 'error', text: error instanceof Error ? error.message : 'Could not initialize starter scene.' } };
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

type Graph = { nodes: readonly StudioNode[]; edges: readonly StudioEdge[] };
/** Whether two states hold the same blocks and wires. Selecting a block, or measuring it, is not a change. */
export function sameGraph(left: Graph, right: Graph): boolean {
  return left.nodes.length === right.nodes.length && left.edges.length === right.edges.length
    && left.nodes.every((node, index) => { const other = right.nodes[index]; return node.id === other.id && node.data === other.data && node.position === other.position; })
    && left.edges.every((edge, index) => {
      const other = right.edges[index];
      return edge.id === other.id && edge.source === other.source && edge.target === other.target && edge.sourceHandle === other.sourceHandle && edge.targetHandle === other.targetHandle;
    });
}

type Work = Graph & Record<'timeline' | 'audioTracks' | 'chapters' | 'scene', unknown>;
/** Whether nothing that is saved with a scene differs between two states. */
export function sameWork(left: Work, right: Work): boolean {
  return sameGraph(left, right) && left.timeline === right.timeline && left.audioTracks === right.audioTracks
    && left.chapters === right.chapters && left.scene === right.scene;
}

export async function openProjectWithRecovery(
  id: string,
  options: ProjectReader & {
    projects?: Pick<ProjectSummary, 'id' | 'name'>[];
    readDraft: (key: string) => WorkspaceDraft | null;
    restoreDraft: (draft: WorkspaceDraft) => RestoredDraftResult;
    loadProject: (project: ProjectDocument) => void;
    setProjectState: (patch: { project?: ProjectDocument | null; dirty?: boolean }) => void;
    deleteDraft: (key: string) => void;
    setActiveDraft: (key: string | null) => void;
  },
): Promise<OpenProjectResult | null> {
  options.assertCurrent();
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

  const row = projects?.find((item) => item.id === id);
  if (!row) return null;
  const key = projectDraftKey(row.id);
  let corruptDraftReason: string | null = null;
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
        message: { kind: 'success', text: `Recovered unsaved changes in ${row.name}.` },
      };
    } catch (draftError) {
      deleteDraft(key);
      corruptDraftReason = draftError instanceof Error ? draftError.message : 'The saved draft could not be loaded.';
    }
  }

  try {
    const opened = await options.readProject(row.id);
    options.assertCurrent();
    loadProject(opened);
    setActiveDraft(key);
    return {
      loaded: true,
      activeDraftKey: key,
      latestProject: opened,
      projectName: opened.name,
      assets: opened.assets ?? [],
      message: corruptDraftReason
        ? { kind: 'error', text: `Discarded corrupt draft for "${row.name}" and opened the saved version: ${corruptDraftReason}` }
        : { kind: 'success', text: `Opened ${opened.name}.` },
    };
  } catch (error) {
    return {
      loaded: false,
      message: {
        kind: 'error',
        text: `Could not open "${row.name}": ${error instanceof Error ? error.message : 'request failed'}. Select it again to retry.`,
      },
    };
  }
}
