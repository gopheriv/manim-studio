import type { ProjectDocument } from './types';
import { browserAccountId } from './api';
import { isValidWorkspaceDraft } from './workspace/projectValidation';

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
  return `${draftPrefix()}${encodeURIComponent(key)}`;
}

function draftPrefix(): string {
  const account = browserAccountId();
  return account ? `manim-studio.account.${account}.draft.v1:` : DRAFT_PREFIX;
}

function activeKey(): string {
  const account = browserAccountId();
  return account ? `${draftPrefix()}active` : ACTIVE_DRAFT_KEY;
}

export function readWorkspaceDraft(key: string, storage?: Storage): WorkspaceDraft | null {
  try {
    const raw = resolveStorage(storage)?.getItem(storageKey(key));
    if (!raw) return null;
    const value: unknown = JSON.parse(raw);
    if (!isValidWorkspaceDraft(value, key)) return null;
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
    const prefix = draftPrefix();
    for (let index = 0; index < target.length; index += 1) {
      const key = target.key(index);
      if (!key?.startsWith(prefix)) continue;
      const draft = readWorkspaceDraft(decodeURIComponent(key.slice(prefix.length)), target);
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
    return resolveStorage(storage)?.getItem(activeKey()) ?? null;
  } catch {
    return null;
  }
}

export function setActiveDraftKey(key: string | null, storage?: Storage): void {
  try {
    const target = resolveStorage(storage);
    if (!target) return;
    if (key) target.setItem(activeKey(), key);
    else target.removeItem(activeKey());
  } catch {
    // The workspace remains usable when browser storage is unavailable.
  }
}
