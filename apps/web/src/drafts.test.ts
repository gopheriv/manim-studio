import { afterEach, describe, expect, it, vi } from 'vitest';
import {
  activeDraftKey, deleteWorkspaceDraft, invalidateWorkspaceDraftIndex, listWorkspaceDrafts, listWorkspaceDraftSummaries, readWorkspaceDraft,
  setActiveDraftKey, writeWorkspaceDraft, type WorkspaceDraft,
} from './drafts';
import { setBrowserSession } from './api';
import type { ProjectDocument } from './types';

class MemoryStorage implements Storage {
  private entries = new Map<string, string>();
  get length() { return this.entries.size; }
  clear() { this.entries.clear(); }
  getItem(key: string) { return this.entries.get(key) ?? null; }
  key(index: number) { return [...this.entries.keys()][index] ?? null; }
  removeItem(key: string) { this.entries.delete(key); }
  setItem(key: string, value: string) { this.entries.set(key, value); }
}

const project = {
  schemaVersion: '1.0.0', id: 'project-a', name: 'Parabola',
  graph: { schemaVersion: '1.0.0', nodes: [{ id: 'curve', componentId: 'geometry.function_graph', parameters: { expression: 'x**2+3' }, position: { x: 10, y: 20 } }], edges: [] },
  timeline: [], scene: { background: '#101722', quality: 'preview', frameRate: 30, frameWidth: 14.222, frameHeight: 8 },
  activeSceneId: 'scene-a', scenes: [], createdAt: '2026-01-01T00:00:00Z', updatedAt: '2026-01-01T00:00:00Z',
} as unknown as ProjectDocument;

const draft = (key: string): WorkspaceDraft => ({
  key, projectId: key.startsWith('project:') ? key.slice('project:'.length) : null,
  projectName: project.name, project, dirty: true, updatedAt: '2026-01-01T00:01:00Z',
});

describe('recoverable workspace drafts', () => {
  it('round-trips an unsaved new project through storage and exposes it for recovery', () => {
    const storage = new MemoryStorage();
    const record = draft('new:draft-a');
    writeWorkspaceDraft(record, storage);
    setActiveDraftKey(record.key, storage);

    expect(readWorkspaceDraft(record.key, storage)).toEqual(record);
    expect(activeDraftKey(storage)).toBe(record.key);
    expect(listWorkspaceDrafts(storage)).toEqual([record]);
  });

  it('recovers valid drafts in newest-first order despite a malformed key between them', () => {
    const storage = new MemoryStorage();
    const older = draft('new:older');
    const newer = { ...draft('new:newer'), updatedAt: '2026-01-02T00:00:00Z' };
    writeWorkspaceDraft(older, storage);
    const firstKey = storage.key(0)!;
    const malformedKey = firstKey.slice(0, -encodeURIComponent(older.key).length) + '%';
    storage.setItem(malformedKey, 'untouched');
    writeWorkspaceDraft(newer, storage);

    expect(listWorkspaceDrafts(storage)).toEqual([newer, older]);
    expect(storage.getItem(malformedKey)).toBe('untouched');
    expect(readWorkspaceDraft(newer.key, storage)).toEqual(newer);
    expect(readWorkspaceDraft(older.key, storage)).toEqual(older);
  });

  it('keeps drafts isolated by saved project and can discard one after saving', () => {
    const storage = new MemoryStorage();
    const first = draft('project:project-a');
    const second = { ...draft('project:project-b'), project: { ...project, id: 'project-b' } };
    writeWorkspaceDraft(first, storage);
    writeWorkspaceDraft(second, storage);

    expect(readWorkspaceDraft(first.key, storage)?.project.graph.nodes[0].parameters.expression).toBe('x**2+3');
    expect(readWorkspaceDraft(second.key, storage)?.project.id).toBe('project-b');
    deleteWorkspaceDraft(first.key, storage);
    expect(readWorkspaceDraft(first.key, storage)).toBeNull();
    expect(listWorkspaceDrafts(storage)).toEqual([second]);
  });
});

const localPayload = (key: string) => `manim-studio.workspace-draft.v1:${encodeURIComponent(key)}`;
const localIndex = (key: string) => `manim-studio.workspace-draft-index.v1:${encodeURIComponent(key)}`;

describe('metadata-only recovery menu', () => {
  afterEach(() => { setBrowserSession(null); vi.restoreAllMocks(); });

  it('migrates valid legacy entries without touching payloads, then lists with zero full reads/parses', () => {
    const storage = new MemoryStorage();
    const records = Array.from({ length: 36 }, (_, i) => ({
      ...draft(`new:lesson ${i}`), updatedAt: new Date(Date.UTC(2026, 0, i + 1)).toISOString(),
    }));
    for (const record of records) storage.setItem(localPayload(record.key), JSON.stringify(record));
    storage.setItem(localPayload('bad') + '%', 'leave malformed keys alone');
    const get = vi.spyOn(storage, 'getItem');
    expect(listWorkspaceDraftSummaries(storage).map((item) => item.key)).toEqual(records.map((r) => r.key).reverse());
    for (const record of records) expect(storage.getItem(localPayload(record.key))).toBe(JSON.stringify(record));
    get.mockClear();
    const parse = vi.spyOn(JSON, 'parse');
    const result = listWorkspaceDraftSummaries(storage);
    expect(result).toHaveLength(36);
    expect(result[0]).not.toHaveProperty('project');
    expect(get.mock.calls.some(([key]) => key.startsWith('manim-studio.workspace-draft.v1:'))).toBe(false);
    expect(parse.mock.calls).toHaveLength(0);
    expect(readWorkspaceDraft(records[0].key, storage)).toEqual(records[0]);
  });

  it('rebuilds corrupt, missing or forged sidecars from validated payloads; never deletes a corrupt payload', () => {
    const storage = new MemoryStorage();
    const record = draft('new:one');
    writeWorkspaceDraft(record, storage);
    for (const meta of ['invalid', JSON.stringify({ ...record, projectName: 'Wrong' }), null]) {
      if (meta === null) storage.removeItem(localIndex(record.key)); else storage.setItem(localIndex(record.key), meta);
      expect(listWorkspaceDraftSummaries(storage).map((i) => i.projectName)).toEqual([record.projectName]);
    }
    storage.setItem(localPayload(record.key), '{"invalid":true}');
    expect(readWorkspaceDraft(record.key, storage)).toBe(null);
    expect(listWorkspaceDraftSummaries(storage)).toEqual([]);
    expect(storage.getItem(localPayload(record.key))).toBe('{"invalid":true}');
  });

  it('does not trust an old saved sidecar after a writer changed a payload while this app was closed', () => {
    const previousTab = new MemoryStorage();
    const nextTab = new MemoryStorage();
    const original = draft('new:closed');
    writeWorkspaceDraft(original, previousTab);
    for (let i = 0; i < previousTab.length; i++) {
      const key = previousTab.key(i)!;
      nextTab.setItem(key, previousTab.getItem(key)!);
    }
    nextTab.setItem(localPayload(original.key), JSON.stringify({ ...original, projectName: 'Offline edit' }));
    expect(listWorkspaceDraftSummaries(nextTab)[0].projectName).toBe('Offline edit');
    expect(readWorkspaceDraft(original.key, nextTab)?.projectName).toBe('Offline edit');
  });

  it('updates the menu after a legacy tab overwrites or removes a payload (same length/count allowed)', () => {
    const storage = new MemoryStorage();
    const record = draft('new:tab');
    writeWorkspaceDraft(record, storage);
    const overwrite = { ...record, projectName: 'Changed!' };
    storage.setItem(localPayload(record.key), JSON.stringify(overwrite));
    expect(invalidateWorkspaceDraftIndex({ storageArea: storage, key: localPayload(record.key) }, storage)).toBe(true);
    expect(listWorkspaceDraftSummaries(storage)[0].projectName).toBe('Changed!');
    expect(readWorkspaceDraft(record.key, storage)).toEqual(overwrite);
    storage.removeItem(localPayload(record.key));
    expect(listWorkspaceDraftSummaries(storage)).toEqual([]);
    storage.clear();
    expect(invalidateWorkspaceDraftIndex({ storageArea: storage, key: null }, storage)).toBe(true);
  });

  it('saves the full record even if its sidecar fails, and preserves it if a later document write fails', () => {
    const storage = new MemoryStorage();
    const original = draft('new:limits');
    expect(writeWorkspaceDraft(original, storage)).toBe(true);
    const realSet = storage.setItem.bind(storage);
    const set = vi.spyOn(storage, 'setItem');
    set.mockImplementation((key, value) => {
      if (key === localIndex(original.key)) throw new Error('index denied');
      realSet(key, value);
    });
    const updated = { ...original, projectName: 'New name', updatedAt: '2026-09-01' };
    expect(writeWorkspaceDraft(updated, storage)).toBe(true);
    expect(listWorkspaceDraftSummaries(storage)[0].projectName).toBe('New name');
    set.mockImplementation(() => { throw new Error('storage denied'); });
    expect(writeWorkspaceDraft({ ...updated, projectName: 'Not saved' }, storage)).toBe(false);
    expect(readWorkspaceDraft(original.key, storage)).toEqual(updated);
    expect(listWorkspaceDraftSummaries(storage)[0].projectName).toBe('New name');
  });

  it('can sacrifice only this account’s disposable index before retrying a full-storage payload write', () => {
    const storage = new MemoryStorage();
    const original = draft('new:quota');
    writeWorkspaceDraft(original, storage);
    storage.setItem('manim-studio.account.other.draft-index.v1:else', 'not ours');
    const realSet = storage.setItem.bind(storage);
    vi.spyOn(storage, 'setItem').mockImplementation((key, value) => {
      if (key === localPayload(original.key) && storage.getItem(localIndex(original.key))) {
        throw new DOMException('storage full', 'QuotaExceededError');
      }
      realSet(key, value);
    });
    const changed = { ...original, projectName: 'Recovered space' };
    expect(writeWorkspaceDraft(changed, storage)).toBe(true);
    expect(readWorkspaceDraft(changed.key, storage)).toEqual(changed);
    expect(storage.getItem('manim-studio.account.other.draft-index.v1:else')).toBe('not ours');
  });

  it('keeps metadata, active markers and restored documents isolated across accounts', () => {
    const storage = new MemoryStorage();
    const key = 'new:same-key';
    const asAccount = (id: string) => setBrowserSession({ hosted: true, csrfToken: null, account: { id, username: id } });
    for (const account of ['alice', 'bob']) {
      asAccount(account);
      expect(listWorkspaceDraftSummaries(storage)).toEqual([]);
      writeWorkspaceDraft({ ...draft(key), projectName: account }, storage);
      setActiveDraftKey(key, storage);
      expect(listWorkspaceDraftSummaries(storage).map((v) => v.projectName)).toEqual([account]);
    }
    deleteWorkspaceDraft(key, storage); // Bob's only.
    asAccount('alice');
    expect(listWorkspaceDraftSummaries(storage).map((v) => v.projectName)).toEqual(['alice']);
    expect(readWorkspaceDraft(key, storage)?.projectName).toBe('alice');
    setBrowserSession(null);
    expect(listWorkspaceDraftSummaries(storage)).toEqual([]);
    expect(readWorkspaceDraft(key, storage)).toBeNull();
  });
});
