import { describe, expect, it } from 'vitest';
import {
  activeDraftKey, deleteWorkspaceDraft, listWorkspaceDrafts, readWorkspaceDraft,
  setActiveDraftKey, writeWorkspaceDraft, type WorkspaceDraft,
} from './drafts';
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
