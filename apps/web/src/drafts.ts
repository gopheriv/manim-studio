import type { ProjectDocument } from './types';

const DRAFT_PREFIX = 'manim-studio.workspace-draft.v1:';
const ACTIVE_DRAFT_KEY = 'manim-studio.active-workspace-draft.v1';

export type WorkspaceDraft = {
  key: string;
  projectId: string | null;
  projectName: string;
  project: ProjectDocument;
  dirty: boolean;
  updatedAt: string;
};

export function projectDraftKey(projectId: string): string {
  return `project:${projectId}`;
}

export function newDraftKey(id: string): string {
  return `new:${id}`;
}

function resolveStorage(storage?: Storage): Storage | null {
  if (storage) return storage;
  try {
    return globalThis.localStorage;
  } catch {
    return null;
  }
}

function storageKey(key: string): string {
  return `${DRAFT_PREFIX}${encodeURIComponent(key)}`;
}

export function readWorkspaceDraft(key: string, storage?: Storage): WorkspaceDraft | null {
  try {
    const raw = resolveStorage(storage)?.getItem(storageKey(key));
    if (!raw) return null;
    const value = JSON.parse(raw) as WorkspaceDraft;
    if (value.key !== key || !value.project || !value.project.graph || !value.project.scene) return null;
    return value;
  } catch {
    return null;
  }
}

export function writeWorkspaceDraft(draft: WorkspaceDraft, storage?: Storage): boolean {
  try {
    const target = resolveStorage(storage);
    if (!target) return false;
    target.setItem(storageKey(draft.key), JSON.stringify(draft));
    return true;
  } catch {
    return false;
  }
}

export function listWorkspaceDrafts(storage?: Storage): WorkspaceDraft[] {
  try {
    const target = resolveStorage(storage);
    if (!target) return [];
    const drafts: WorkspaceDraft[] = [];
    for (let index = 0; index < target.length; index += 1) {
      const key = target.key(index);
      if (!key?.startsWith(DRAFT_PREFIX)) continue;
      const draft = readWorkspaceDraft(decodeURIComponent(key.slice(DRAFT_PREFIX.length)), target);
      if (draft) drafts.push(draft);
    }
    return drafts.sort((a, b) => b.updatedAt.localeCompare(a.updatedAt));
  } catch {
    return [];
  }
}

export function deleteWorkspaceDraft(key: string, storage?: Storage): void {
  try {
    resolveStorage(storage)?.removeItem(storageKey(key));
  } catch {
    // Draft cleanup should not prevent saving the project remotely.
  }
}

export function activeDraftKey(storage?: Storage): string | null {
  try {
    return resolveStorage(storage)?.getItem(ACTIVE_DRAFT_KEY) ?? null;
  } catch {
    return null;
  }
}

export function setActiveDraftKey(key: string | null, storage?: Storage): void {
  try {
    const target = resolveStorage(storage);
    if (!target) return;
    if (key) target.setItem(ACTIVE_DRAFT_KEY, key);
    else target.removeItem(ACTIVE_DRAFT_KEY);
  } catch {
    // The workspace remains usable when browser storage is unavailable.
  }
}
