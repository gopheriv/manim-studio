import { createElement, type ReactElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { api, ApiError, setBrowserSession } from './api';
import {
  bootWorkspaceWithRecovery,
  openProjectWithRecovery,
  restoreWorkspaceDraftWithDeps,
} from './App';
import { ErrorBoundary, resetActiveDraftAndReload } from './components/ErrorBoundary';
import { Inspector, isHttpCitationUrl } from './components/inspector/Inspector';
import { activeDraftKey, newDraftKey, projectDraftKey, setActiveDraftKey, type WorkspaceDraft } from './drafts';
import { useStudio } from './store';
import type { ComponentDefinition, NodeExplanation, ProjectDocument, StudioEdge, StudioNode } from './types';
import { sameGraph } from './workspace/recovery';

function makeComponent(id: string, name: string, category: string, kind: string): ComponentDefinition {
  return {
    id,
    version: '1.0.0',
    name,
    category,
    description: `${name} component`,
    engine: 'manim_ce',
    kind,
    parameters: {},
    inputs: [],
    outputs: [],
    tags: [],
  };
}

const starterComponents: ComponentDefinition[] = [
  makeComponent('geometry.circle', 'Circle', 'Geometry', 'circle'),
  makeComponent('animation.create', 'Create', 'Animation', 'create'),
  makeComponent('animation.shift', 'Shift', 'Animation', 'shift'),
];

function makeProject(id: string, name: string, componentId = 'geometry.circle'): ProjectDocument {
  const now = '2026-01-01T00:00:00Z';
  return {
    schemaVersion: '1.0.0',
    id,
    name,
    graph: {
      schemaVersion: '1.0.0',
      nodes: [{ id: 'node-1', componentId, parameters: {}, position: { x: 0, y: 0 } }],
      edges: [],
    },
    timeline: [],
    scene: { background: '#101722', quality: 'preview', frameRate: 30, frameWidth: 14.222, frameHeight: 8 },
    scenes: [],
    activeSceneId: null,
    assets: [],
    createdAt: now,
    updatedAt: now,
  };
}

function makeDraft(key: string, project: ProjectDocument, dirty = true): WorkspaceDraft {
  return {
    key,
    projectId: key.startsWith('project:') ? project.id : null,
    projectName: project.name,
    project,
    dirty,
    updatedAt: '2026-01-01T00:05:00Z',
  };
}

class MemoryStorage implements Storage {
  private entries = new Map<string, string>();
  get length() { return this.entries.size; }
  clear() { this.entries.clear(); }
  getItem(key: string) { return this.entries.get(key) ?? null; }
  key(index: number) { return [...this.entries.keys()][index] ?? null; }
  removeItem(key: string) { this.entries.delete(key); }
  setItem(key: string, value: string) { this.entries.set(key, value); }
}

describe('M4 frontend hardening', () => {
  const originalFetch = globalThis.fetch;
  const originalWindow = globalThis.window;

  beforeEach(() => {
    useStudio.setState({
      nodes: [],
      edges: [],
      timeline: [],
      project: null,
      dirty: false,
      selectedNodeId: null,
      components: starterComponents,
      nodeIssues: {},
      historyPast: [],
      historyFuture: [],
      clipboard: null,
      pasteCount: 0,
    });
  });

  afterEach(() => {
    setBrowserSession(null);
    globalThis.fetch = originalFetch;
    if (originalWindow === undefined) {
      delete (globalThis as { window?: unknown }).window;
    } else {
      globalThis.window = originalWindow;
    }
    vi.restoreAllMocks();
  });

  describe('ErrorBoundary & draft reset recovery', () => {
    it('captures render errors via getDerivedStateFromError and renders reload + draft-clear controls', () => {
      const derived = ErrorBoundary.getDerivedStateFromError(new Error('Corrupt node schema'));
      expect(derived.error?.message).toBe('Corrupt node schema');

      const boundary = new ErrorBoundary({ children: createElement('div', null, 'Healthy') });
      expect(renderToStaticMarkup(boundary.render() as ReactElement)).toBe('<div>Healthy</div>');

      boundary.state = derived;
      const html = renderToStaticMarkup(boundary.render() as ReactElement);
      expect(html).toContain('Something went wrong');
      expect(html).toContain('Corrupt node schema');
      expect(html).toContain('Reload page');
      expect(html).toContain('Clear active draft &amp; reload');
    });

    it('clears the active draft key and reloads the page on resetActiveDraftAndReload', () => {
      const storage = new MemoryStorage();
      setActiveDraftKey('new:broken-draft', storage);
      expect(activeDraftKey(storage)).toBe('new:broken-draft');
      const reload = vi.fn();

      resetActiveDraftAndReload(() => setActiveDraftKey(null, storage), reload);

      expect(activeDraftKey(storage)).toBeNull();
      expect(reload).toHaveBeenCalledTimes(1);
    });

    it('renders a compact inline recovery fallback for pane-level ErrorBoundary instances', () => {
      const boundary = new ErrorBoundary({
        inline: true,
        fallbackTitle: 'Canvas error',
        children: createElement('div', null, 'Canvas'),
      });
      boundary.state = ErrorBoundary.getDerivedStateFromError(new Error('Invalid viewport'));
      const html = renderToStaticMarkup(boundary.render() as ReactElement);
      expect(html).toContain('pane-error-fallback');
      expect(html).toContain('Canvas error');
      expect(html).toContain('Invalid viewport');
      expect(html).toContain('Retry panel');
    });
  });

  describe('api.ts unified 401 session expiry and error parsing', () => {
    function stubWindowReload() {
      const reload = vi.fn();
      globalThis.window = { location: { reload } } as unknown as Window & typeof globalThis;
      return reload;
    }

    it('reloads on 401 for authenticated sessions across request, previewFrame, and downloadAsset', async () => {
      const reload = stubWindowReload();
      setBrowserSession({ hosted: true, account: { id: 'acc-1', username: 'alice' }, csrfToken: 'csrf-1' });

      globalThis.fetch = vi.fn(async () => new Response(JSON.stringify({ detail: 'Session expired' }), {
        status: 401,
        statusText: 'Unauthorized',
        headers: { 'Content-Type': 'application/json' },
      })) as typeof fetch;

      const sample = makeProject('proj-sample', 'Sample');
      await expect(api.projects()).rejects.toMatchObject({ message: 'Session expired', status: 401 });
      await expect(api.previewFrame(sample.graph, [], sample.scene, 0)).rejects.toMatchObject({ message: 'Session expired', status: 401 });
      await expect(api.downloadAsset('proj-1', 'asset-1')).rejects.toMatchObject({ message: 'Session expired', status: 401 });

      expect(reload).toHaveBeenCalledTimes(3);
    });

    it('does not reload on 401 for /api/session endpoints or unauthenticated sessions', async () => {
      const reload = stubWindowReload();
      setBrowserSession({ hosted: true, account: null, csrfToken: null });

      globalThis.fetch = vi.fn(async () => new Response(JSON.stringify({ detail: 'Invalid credentials' }), {
        status: 401,
        statusText: 'Unauthorized',
        headers: { 'Content-Type': 'application/json' },
      })) as typeof fetch;

      await expect(api.projects()).rejects.toMatchObject({ message: 'Invalid credentials', status: 401 });

      setBrowserSession({ hosted: true, account: { id: 'acc-1', username: 'alice' }, csrfToken: 'csrf-1' });
      await expect(api.login('alice', 'bad-pass')).rejects.toMatchObject({ message: 'Invalid credentials', status: 401 });

      expect(reload).not.toHaveBeenCalled();
    });

    it('parses structured validation issues and status consistently in previewFrame and downloadAsset', async () => {
      stubWindowReload();
      const issues = [{ code: 'graph.invalid', message: 'Missing required input' }];
      globalThis.fetch = vi.fn(async () => new Response(JSON.stringify({ detail: issues }), {
        status: 422,
        statusText: 'Unprocessable Content',
        headers: { 'Content-Type': 'application/json' },
      })) as typeof fetch;

      const sample = makeProject('proj-sample', 'Sample');
      await expect(api.previewFrame(sample.graph, [], sample.scene, 1)).rejects.toEqual(
        expect.objectContaining({
          message: 'Missing required input',
          issues,
          status: 422,
        }),
      );
      try {
        await api.downloadAsset('proj-1', 'asset-1');
        expect.unreachable('Expected downloadAsset to throw ApiError');
      } catch (error) {
        expect(error).toBeInstanceOf(ApiError);
        expect((error as ApiError).status).toBe(422);
        expect((error as ApiError).issues).toEqual(issues);
      }
    });

    it('returns previewFrame metadata and downloadAsset blob on success', async () => {
      globalThis.fetch = vi.fn(async (input) => {
        const url = String(input);
        if (url === '/api/graphs/preview-frame') {
          return new Response(new Uint8Array([1, 2, 3]), {
            status: 200,
            headers: { 'X-Preview-Duration-Ms': '142', 'X-Preview-Time': '2.5' },
          });
        }
        return new Response('asset-bytes', { status: 200 });
      }) as typeof fetch;

      const sample = makeProject('proj-sample', 'Sample');
      const frame = await api.previewFrame(sample.graph, [], sample.scene, 2);
      expect(frame.durationMs).toBe(142);
      expect(frame.time).toBe(2.5);
      expect(frame.blob.size).toBe(3);

      const blob = await api.downloadAsset('proj-1', 'asset-1');
      expect(await blob.text()).toBe('asset-bytes');
    });
  });

  describe('App.tsx boot and openProject draft recovery', () => {
    it('discards a corrupt active draft during boot and falls back to the saved project with an error toast', async () => {
      const validProject = makeProject('proj-valid', 'Valid Project');
      const corruptProject = makeProject('proj-corrupt', 'Corrupt Draft', 'unknown.component');
      const corruptDraft = makeDraft(newDraftKey('bad-1'), corruptProject);
      const deletedKeys: string[] = [];
      const activeKeys: Array<string | null> = [];

      const result = await bootWorkspaceWithRecovery({
        components: starterComponents,
        projects: [validProject],
        readProject: async () => validProject,
        assertCurrent: () => undefined,
        selectedDraftKey: corruptDraft.key,
        selectedDraft: corruptDraft,
        restoreDraft: (draft) => restoreWorkspaceDraftWithDeps(draft, {
          projects: [validProject],
          loadProject: (project) => useStudio.getState().loadProject(project),
          setProjectState: (patch) => useStudio.setState(patch),
          getLoadedProject: () => useStudio.getState().project,
          writeDraft: () => true,
          deleteDraft: (key) => deletedKeys.push(key),
          setActiveDraft: (key) => activeKeys.push(key),
          newId: () => 'new-id',
        }),
        loadProject: (project) => useStudio.getState().loadProject(project),
        setProjectState: (patch) => useStudio.setState(patch),
        deleteDraft: (key) => deletedKeys.push(key),
        setActiveDraft: (key) => activeKeys.push(key),
        newId: () => 'starter-id',
      });

      expect(deletedKeys).toEqual([corruptDraft.key]);
      expect(activeKeys).toEqual([projectDraftKey(validProject.id)]);
      expect(result.activeDraftKey).toBe(projectDraftKey(validProject.id));
      expect(result.projectName).toBe('Valid Project');
      expect(result.message?.kind).toBe('error');
      expect(result.message?.text).toContain('Discarded corrupt draft');
      expect(useStudio.getState().project?.id).toBe('proj-valid');
    });

    it('falls back to the starter graph during boot when both draft and saved project fail to load', async () => {
      const brokenSaved = makeProject('proj-broken', 'Broken Saved', 'unknown.saved');
      const corruptDraft = makeDraft(projectDraftKey('proj-broken'), brokenSaved);
      const deletedKeys: string[] = [];
      const activeKeys: Array<string | null> = [];

      const result = await bootWorkspaceWithRecovery({
        components: starterComponents,
        projects: [brokenSaved],
        readProject: async () => brokenSaved,
        assertCurrent: () => undefined,
        selectedDraftKey: corruptDraft.key,
        selectedDraft: corruptDraft,
        restoreDraft: (draft) => restoreWorkspaceDraftWithDeps(draft, {
          projects: [brokenSaved],
          loadProject: (project) => useStudio.getState().loadProject(project),
          setProjectState: (patch) => useStudio.setState(patch),
          getLoadedProject: () => useStudio.getState().project,
          writeDraft: () => true,
          deleteDraft: (key) => deletedKeys.push(key),
          setActiveDraft: (key) => activeKeys.push(key),
          newId: () => 'new-id',
        }),
        loadProject: (project) => useStudio.getState().loadProject(project),
        setProjectState: (patch) => useStudio.setState(patch),
        deleteDraft: (key) => deletedKeys.push(key),
        setActiveDraft: (key) => activeKeys.push(key),
        newId: () => 'starter-1',
      });

      expect(deletedKeys).toEqual([corruptDraft.key]);
      expect(result.activeDraftKey).toBe('new:starter-1');
      expect(result.projectName).toBe('Circle transformation');
      expect(result.message?.kind).toBe('error');
      expect(useStudio.getState().nodes.length).toBe(3);
      expect(useStudio.getState().project).toBeNull();
    });

    it('openProject discards a corrupt standalone draft without clobbering the current workspace', async () => {
      const current = makeProject('proj-current', 'Current Project');
      useStudio.getState().loadProject(current);
      const corruptDraft = makeDraft(newDraftKey('broken'), makeProject('draft-x', 'Broken Draft', 'missing.block'));
      const deletedKeys: string[] = [];

      const result = await openProjectWithRecovery(`draft:${encodeURIComponent(corruptDraft.key)}`, {
        projects: [current],
        readProject: async () => current,
        assertCurrent: () => undefined,
        readDraft: () => corruptDraft,
        restoreDraft: (draft) => restoreWorkspaceDraftWithDeps(draft, {
          projects: [current],
          loadProject: (project) => useStudio.getState().loadProject(project),
          setProjectState: (patch) => useStudio.setState(patch),
          getLoadedProject: () => useStudio.getState().project,
          writeDraft: () => true,
          deleteDraft: (key) => deletedKeys.push(key),
          setActiveDraft: () => undefined,
          newId: () => 'unused',
        }),
        loadProject: (project) => useStudio.getState().loadProject(project),
        setProjectState: (patch) => useStudio.setState(patch),
        deleteDraft: (key) => deletedKeys.push(key),
        setActiveDraft: () => undefined,
      });

      expect(result?.loaded).toBe(false);
      expect(result?.message.kind).toBe('error');
      expect(result?.message.text).toContain('Discarded corrupt draft');
      expect(deletedKeys).toEqual([corruptDraft.key]);
      expect(useStudio.getState().project?.id).toBe('proj-current');
    });

    it('openProject discards a corrupt saved-project draft and opens the saved project cleanly', async () => {
      const saved = makeProject('proj-1', 'Saved Scene');
      const corruptDraft = makeDraft(projectDraftKey('proj-1'), makeProject('proj-1', 'Saved Scene', 'bad.component'));
      const deletedKeys: string[] = [];
      const activeKeys: Array<string | null> = [];

      const result = await openProjectWithRecovery('proj-1', {
        projects: [saved],
        readProject: async () => saved,
        assertCurrent: () => undefined,
        readDraft: () => corruptDraft,
        restoreDraft: () => { throw new Error('not used for saved project draft'); },
        loadProject: (project) => useStudio.getState().loadProject(project),
        setProjectState: (patch) => useStudio.setState(patch),
        deleteDraft: (key) => deletedKeys.push(key),
        setActiveDraft: (key) => activeKeys.push(key),
      });

      expect(result?.loaded).toBe(true);
      expect(result?.projectName).toBe('Saved Scene');
      expect(result?.message.kind).toBe('error');
      expect(result?.message.text).toContain('Discarded corrupt draft');
      expect(deletedKeys).toEqual([projectDraftKey('proj-1')]);
      expect(activeKeys).toEqual([projectDraftKey('proj-1')]);
      expect(useStudio.getState().project?.id).toBe('proj-1');
    });
  });

  describe('Inspector safe citation links', () => {
    it('recognizes only http: and https: URLs as external citation links', () => {
      expect(isHttpCitationUrl('https://docs.manim.community/en/stable/reference.html')).toBe(true);
      expect(isHttpCitationUrl('http://localhost:8000/docs')).toBe(true);
      expect(isHttpCitationUrl('  HTTPS://example.com/guide  ')).toBe(true);
      expect(isHttpCitationUrl('repo://components/geometry/circle.json')).toBe(false);
      expect(isHttpCitationUrl('package://manim/0.21.0')).toBe(false);
      expect(isHttpCitationUrl('javascript:alert(1)')).toBe(false);
      expect(isHttpCitationUrl('data:text/plain,hello')).toBe(false);
      expect(isHttpCitationUrl('/relative/path')).toBe(false);
      expect(isHttpCitationUrl('')).toBe(false);
    });

    it('renders http/https evidence as <a> and non-HTTP schemes as plain <span>', () => {
      const node: StudioNode = {
        id: 'node-1',
        type: 'studio',
        position: { x: 0, y: 0 },
        data: {
          componentId: 'geometry.circle',
          name: 'Circle',
          category: 'Geometry',
          description: 'Creates a circle',
          kind: 'circle',
          executionBehavior: 'object',
          parameters: {},
          inputs: [],
          outputs: [],
        },
      };
      const explanation: NodeExplanation = {
        componentId: 'geometry.circle',
        explanation: 'Draws a circle.',
        parameterNotes: [],
        caveats: [],
        evidence: [
          {
            recordId: 'ev-http',
            kind: 'doc',
            title: 'Manim Circle',
            sourceTitle: 'ManimCE Docs',
            sourceUrl: 'https://docs.manim.community/en/stable/reference/manim.mobject.geometry.arc.Circle.html',
            sourceVersion: '0.21.0',
            retrievedAt: null,
            supportedManimVersions: ['0.21.0'],
            score: 1,
            excerpt: 'Circle',
          },
          {
            recordId: 'ev-repo',
            kind: 'registry',
            title: 'Registry Entry',
            sourceTitle: 'Local Component Registry',
            sourceUrl: 'repo://components/geometry.circle.json',
            sourceVersion: '1.0.0',
            retrievedAt: null,
            supportedManimVersions: ['0.21.0'],
            score: 0.9,
            excerpt: 'Circle spec',
          },
          {
            recordId: 'ev-pkg',
            kind: 'package',
            title: 'Package Entry',
            sourceTitle: 'Manim Package',
            sourceUrl: 'package://manim-ce/0.21.0',
            sourceVersion: '0.21.0',
            retrievedAt: null,
            supportedManimVersions: ['0.21.0'],
            score: 0.8,
            excerpt: 'Package',
          },
        ],
      };

      const html = renderToStaticMarkup(
        createElement(Inspector, {
          node,
          words: [],
          texMissing: false,
          onSelect: () => undefined,
          onPreviewFrame: () => undefined,
          onAddTimeline: () => undefined,
          canExplain: true,
          explaining: false,
          explanation,
          onExplain: () => undefined,
        }),
      );

      expect(html).toContain('<a href="https://docs.manim.community/en/stable/reference/manim.mobject.geometry.arc.Circle.html" target="_blank" rel="noreferrer">ManimCE Docs');
      expect(html).toContain('<span class="explanation-source-text" title="repo://components/geometry.circle.json">Local Component Registry</span>');
      expect(html).toContain('<span class="explanation-source-text" title="package://manim-ce/0.21.0">Manim Package</span>');
      expect(html).not.toContain('href="repo://');
      expect(html).not.toContain('href="package://');
    });
  });
});

describe('what counts as a change while another project loads', () => {
  const block = { id: 'a', data: {}, position: { x: 0, y: 0 } } as StudioNode;
  const wire = { id: 'w', source: 'a', target: 'b' } as StudioEdge;
  const before = { nodes: [block], edges: [wire] };

  it('leaves out selecting and measuring', () => {
    expect(sameGraph(before, { nodes: [{ ...block, selected: true, measured: { width: 9, height: 9 } }], edges: [{ ...wire, selected: true }] })).toBe(true);
  });

  it('sees a moved, edited, added or rewired block', () => {
    expect(sameGraph(before, { ...before, nodes: [{ ...block, position: { x: 1, y: 0 } }] })).toBe(false);
    expect(sameGraph(before, { ...before, nodes: [{ ...block, data: { ...block.data } }] })).toBe(false);
    expect(sameGraph(before, { ...before, nodes: [block, { ...block, id: 'b' }] })).toBe(false);
    expect(sameGraph(before, { ...before, edges: [{ ...wire, target: 'c' }] })).toBe(false);
  });
});
