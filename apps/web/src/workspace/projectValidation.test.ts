import { describe, expect, it } from 'vitest';
import type { ProjectDocument } from '../types';
import {
  isValidBrowserSession,
  isValidProjectDocument,
  isValidWorkspaceDraft,
  parsePortableProjectInput,
} from './projectValidation';

function makeValidProject(): ProjectDocument {
  return {
    schemaVersion: '1.0.0',
    id: 'proj-1',
    name: 'Test Project',
    graph: {
      schemaVersion: '1.0.0',
      nodes: [{ id: 'n1', componentId: 'geometry.circle', parameters: { radius: 1 }, position: { x: 10, y: 20 } }],
      edges: [{ id: 'e1', source: 'n1', target: 'n2', sourceHandle: 'object', targetHandle: 'object' }],
    },
    timeline: [{ id: 'ev1', nodeId: 'n1', start: 0, duration: 1.5, easing: 'linear' }],
    scene: { background: '#101722', quality: 'preview', frameRate: 30, frameWidth: 14.222, frameHeight: 8 },
    createdAt: '2026-01-01T00:00:00Z',
    updatedAt: '2026-01-01T00:00:00Z',
  };
}

describe('projectValidation', () => {
  it('accepts bare 1.0.0 project JSON and v1 portable project bundles with valid base64 assets', () => {
    const project = makeValidProject();
    const bare = parsePortableProjectInput(JSON.stringify(project), 'scene.json');
    expect(bare.project.name).toBe('Test Project');
    expect(bare.embeddedAssets).toEqual([]);

    const portable = parsePortableProjectInput(JSON.stringify({
      format: 'manim-studio-project',
      formatVersion: 1,
      project,
      embeddedAssets: [{ name: 'logo.png', mediaType: 'image/png', dataBase64: 'YWJj' }],
    }), 'bundle.json');
    expect(portable.project.id).toBe('proj-1');
    expect(portable.embeddedAssets).toHaveLength(1);
    expect(portable.embeddedAssets[0].name).toBe('logo.png');
  });

  it('accepts partial scene configs (merged with defaults by loadProject) and rejects malformed scene fields', () => {
    const base = makeValidProject();
    const partialScenes = [
      { background: '#101722', quality: 'preview', frameRate: 30 },
      { frameWidth: 14.222, frameHeight: 8, frameRate: 30 },
      { frameWidth: 14.222, frameHeight: 8, frameRate: 30, pixelWidth: 854, pixelHeight: 480 },
      { background: '#101722', pixelWidth: null, pixelHeight: null },
      {},
    ];
    for (const partial of partialScenes) {
      const candidate = { ...base, scene: partial };
      expect(isValidProjectDocument(candidate), JSON.stringify(partial)).toBe(true);
      expect(parsePortableProjectInput(JSON.stringify(candidate), 'partial.json').project.scene).toEqual(partial);
    }

    const invalidScenes = [
      null,
      [],
      { quality: 'ultra' },
      { background: 123 },
      { frameRate: Number.NaN },
      { pixelWidth: '1920' },
      { pixelHeight: Infinity },
    ];
    for (const invalid of invalidScenes) {
      expect(isValidProjectDocument({ ...base, scene: invalid }), JSON.stringify(invalid)).toBe(false);
    }
  });

  it('rejects malformed JSON, unsupported formats, invalid scenes, and invalid embedded assets', () => {
    expect(() => parsePortableProjectInput('{bad json', 'broken.json')).toThrow(/not valid JSON/);
    expect(() => parsePortableProjectInput('[]', 'arr.json')).toThrow(/not a supported Manim Studio 1.0.0 project/);
    expect(() => parsePortableProjectInput(JSON.stringify({
      format: 'manim-studio-project',
      formatVersion: 2,
      project: makeValidProject(),
      embeddedAssets: [],
    }), 'v2.json')).toThrow(/portable project format is not supported/);
    expect(() => parsePortableProjectInput(JSON.stringify({
      format: 'manim-studio-project',
      formatVersion: 1,
      project: makeValidProject(),
      embeddedAssets: [{ name: 'bad.bin', mediaType: 'application/octet-stream', dataBase64: '!!!not-base64!!!' }],
    }), 'bad-asset.json')).toThrow(/invalid embedded asset/);

    const badScene = { ...makeValidProject(), scene: { background: '#000', quality: 'ultra', frameRate: 30, frameWidth: 14, frameHeight: 8 } };
    expect(isValidProjectDocument(badScene)).toBe(false);
  });

  it('validates localStorage workspace drafts and browser sessions', () => {
    const project = makeValidProject();
    expect(isValidWorkspaceDraft({
      key: 'project:proj-1',
      projectId: 'proj-1',
      projectName: 'Test Project',
      project,
      dirty: true,
      updatedAt: '2026-01-01T00:00:00Z',
    }, 'project:proj-1')).toBe(true);
    expect(isValidWorkspaceDraft({ key: 'wrong-key', project }, 'project:proj-1')).toBe(false);
    expect(isValidWorkspaceDraft({ key: 'project:proj-1', projectId: 'proj-1', projectName: 'X', dirty: 'yes', updatedAt: 't', project }, 'project:proj-1')).toBe(false);

    expect(isValidBrowserSession({ hosted: true, account: { id: 'u1', username: 'alice' }, csrfToken: 'tok' })).toBe(true);
    expect(isValidBrowserSession({ hosted: false, account: null, csrfToken: null })).toBe(true);
    expect(isValidBrowserSession({ hosted: true, account: { id: 123 }, csrfToken: null })).toBe(false);
  });

  it('accepts optional audioTracks and rejects malformed audio clips', () => {
    const base = makeValidProject();
    expect(isValidProjectDocument(base)).toBe(true);
    expect(isValidProjectDocument({
      ...base,
      audioTracks: [
        {
          id: 'audio-1',
          label: 'Intro voiceover',
          kind: 'voiceover',
          assetId: 'asset-1',
          start: 0.5,
          trimStart: 0,
          duration: 3.2,
          volume: 1.0,
          fadeIn: 0,
          fadeOut: 0.1,
          muted: false,
          captionText: 'Matrices transform space.',
        },
      ],
    })).toBe(true);

    expect(isValidProjectDocument({
      ...base,
      audioTracks: [
        {
          id: 'bad-1',
          label: 'Broken clip',
          kind: 'podcast',
          assetId: 'asset-1',
          start: 0,
          trimStart: 0,
          duration: 2,
          volume: 1,
          fadeIn: 0,
          fadeOut: 0,
          muted: false,
        },
      ],
    })).toBe(false);

    expect(isValidProjectDocument({
      ...base,
      audioTracks: [
        {
          id: 'bad-2',
          label: 'Zero duration',
          kind: 'sfx',
          assetId: 'asset-1',
          start: 0,
          trimStart: 0,
          duration: 0,
          volume: 1,
          fadeIn: 0,
          fadeOut: 0,
          muted: false,
        },
      ],
    })).toBe(false);
  });
});
