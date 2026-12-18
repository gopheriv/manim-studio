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
export type WorkspaceDraftSummary = Omit<WorkspaceDraft, 'project'>;

export function projectDraftKey(projectId: string): string { return `project:${projectId}`; }
export function newDraftKey(id: string): string { return `new:${id}`; }

function resolveStorage(storage?: Storage): Storage | null {
  if (storage) return storage;
  try { return globalThis.localStorage; } catch { return null; }
}

function draftPrefix(): string {
  const account = browserAccountId();
  return account ? `manim-studio.account.${account}.draft.v1:` : DRAFT_PREFIX;
}
function indexPrefix(): string {
  const account = browserAccountId();
  return account ? `manim-studio.account.${account}.draft-index.v1:` : 'manim-studio.workspace-draft-index.v1:';
}
function activeKey(): string {
  return browserAccountId() ? `${draftPrefix()}active` : ACTIVE_DRAFT_KEY;
}

type IndexedSummary = { serialized: string; summary: WorkspaceDraftSummary };
// A v1 sidecar is advisory, never proof that a document is readable. Verify each payload once in
// a fresh tab (older open versions may have written it while this app wasn't listening). In steady
// state compare small sidecars only. Independent entries avoid lost updates between drafts/tabs.
const verified = new WeakMap<Storage, Map<string, IndexedSummary>>();

function indexFor(target: Storage) {
  let entries = verified.get(target);
  if (!entries) { entries = new Map(); verified.set(target, entries); }
  return entries;
}

function remember(target: Storage, physicalKey: string, sidecar: string, draft: WorkspaceDraft): WorkspaceDraftSummary {
  const { key, projectId, projectName, dirty, updatedAt } = draft;
  const summary = { key, projectId, projectName, dirty, updatedAt };
  const serialized = JSON.stringify(summary);
  const entries = indexFor(target);
  entries.delete(physicalKey);
  try {
    if (target.getItem(sidecar) !== serialized) target.setItem(sidecar, serialized);
    entries.set(physicalKey, { serialized, summary });
  } catch {
    // The authoritative record is intact even when the smaller index cannot be read or written.
  }
  return summary;
}

function readPayload(target: Storage, physicalKey: string, key: string): WorkspaceDraft | null {
  try {
    const raw = target.getItem(physicalKey);
    if (!raw) return null;
    const value: unknown = JSON.parse(raw);
    return isValidWorkspaceDraft(value, key) ? value : null;
  } catch { return null; }
}

export function readWorkspaceDraft(key: string, storage?: Storage): WorkspaceDraft | null {
  try {
    const target = resolveStorage(storage);
    if (!target) return null;
    const encoded = encodeURIComponent(key);
    const physicalKey = draftPrefix() + encoded;
    const draft = readPayload(target, physicalKey, key);
    if (draft) remember(target, physicalKey, indexPrefix() + encoded, draft);
    else verified.get(target)?.delete(physicalKey);
    return draft;
  } catch { return null; }
}

function reclaimIndexSpace(target: Storage): boolean {
  const prefix = indexPrefix();
  const disposable: string[] = [];
  for (let i = 0; i < target.length; i++) {
    const key = target.key(i);
    if (key?.startsWith(prefix)) disposable.push(key);
  }
  for (const key of disposable) target.removeItem(key);
  return disposable.length > 0;
}

export function writeWorkspaceDraft(draft: WorkspaceDraft, storage?: Storage): boolean {
  try {
    const target = resolveStorage(storage);
    if (!target || !isValidWorkspaceDraft(draft, draft.key)) return false;
    const encoded = encodeURIComponent(draft.key);
    const physicalKey = draftPrefix() + encoded;
    // Commit the document first. Failure must not erase an older recoverable draft or its index.
    const serialized = JSON.stringify(draft);
    try {
      target.setItem(physicalKey, serialized);
    } catch (error) {
      // A disposable index must never take storage away from the user's document.
      if (!(error instanceof Error) || error.name !== 'QuotaExceededError' || !reclaimIndexSpace(target)) throw error;
      target.setItem(physicalKey, serialized);
    }
    remember(target, physicalKey, indexPrefix() + encoded, draft);
    return true;
  } catch { return false; }
}

/** Called by the workspace's storage listener, including when an older tab only writes v1 payloads. */
export function invalidateWorkspaceDraftIndex(event: Pick<StorageEvent, 'storageArea' | 'key'>, storage?: Storage): boolean {
  const target = resolveStorage(storage);
  if (!target || event.storageArea !== target) return false;
  if (event.key === null) {
    verified.delete(target);
    return true;
  }
  verified.get(target)?.delete(event.key);
  return event.key.startsWith(draftPrefix()) && event.key !== activeKey();
}

/** Menu/index API. Never reads or validates a previously verified unchanged draft's full payload. */
export function listWorkspaceDraftSummaries(storage?: Storage): WorkspaceDraftSummary[] {
  try {
    const target = resolveStorage(storage);
    if (!target) return [];
    const prefix = draftPrefix();
    const meta = indexPrefix();
    const active = activeKey();
    const entries = indexFor(target);
    const keys: string[] = [];
    // Snapshot keys before migration adds sidecars (Web Storage does not promise insertion order).
    for (let i = 0; i < target.length; i++) {
      const key = target.key(i);
      if (key?.startsWith(prefix) && key !== active) keys.push(key);
    }
    const summaries: WorkspaceDraftSummary[] = [];
    for (const physicalKey of keys) {
      const encoded = physicalKey.slice(prefix.length);
      let key: string;
      try { key = decodeURIComponent(encoded); } catch { continue; }
      // Only canonical keys can be opened with readWorkspaceDraft. Do not rewrite or remove malformed entries.
      if (encodeURIComponent(key) !== encoded) continue;
      const sidecar = meta + encoded;
      const known = entries.get(physicalKey);
      if (known) {
        try {
          if (target.getItem(sidecar) === known.serialized) {
            summaries.push({ ...known.summary });
            continue;
          }
        } catch { /* Metadata access can fail while the payload is still readable. */ }
        entries.delete(physicalKey);
      }
      const draft = readPayload(target, physicalKey, key);
      if (draft) summaries.push({ ...remember(target, physicalKey, sidecar, draft) });
    }
    return summaries.sort((a, b) => b.updatedAt.localeCompare(a.updatedAt));
  } catch { return []; }
}

/** Full records for callers explicitly requesting documents; the recovery menu only uses summaries. */
export function listWorkspaceDrafts(storage?: Storage): WorkspaceDraft[] {
  return listWorkspaceDraftSummaries(storage).flatMap(({ key }) => {
    const draft = readWorkspaceDraft(key, storage);
    return draft ? [draft] : [];
  });
}

export function deleteWorkspaceDraft(key: string, storage?: Storage): void {
  try {
    const target = resolveStorage(storage);
    if (!target) return;
    const encoded = encodeURIComponent(key);
    const physicalKey = draftPrefix() + encoded;
    target.removeItem(physicalKey);
    verified.get(target)?.delete(physicalKey);
    target.removeItem(indexPrefix() + encoded);
  } catch {
    // Recovery enumerates payload keys: an orphan sidecar cannot resurrect a deleted draft.
  }
}

export function activeDraftKey(storage?: Storage): string | null {
  try { return resolveStorage(storage)?.getItem(activeKey()) ?? null; } catch { return null; }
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
