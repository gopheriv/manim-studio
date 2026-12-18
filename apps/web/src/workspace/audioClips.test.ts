import { describe, expect, it } from 'vitest';
import type { AudioClip, SceneDocument } from '../types';
import { pruneDeletedAssetClips, withoutAssetClips } from './audioClips';

const makeClip = (id: string, assetId: string): AudioClip => ({
  id,
  label: id,
  kind: 'voiceover',
  assetId,
  start: 0,
  trimStart: 0,
  duration: 2,
  volume: 1,
  fadeIn: 0,
  fadeOut: 0,
  muted: false,
});

const emptyScene = (id: string, audioTracks: AudioClip[]): SceneDocument => ({
  id,
  name: id,
  graph: { schemaVersion: '1.0.0', nodes: [], edges: [] },
  timeline: [],
  audioTracks,
  rendererConfig: { background: '#101722', quality: 'preview', frameRate: 30, frameWidth: 14.222, frameHeight: 8 },
  createdAt: '2026-01-01T00:00:00Z',
  updatedAt: '2026-01-01T00:00:00Z',
});

describe('audio clip asset pruning', () => {
  it('returns the same array when no clip references the deleted asset', () => {
    const clips = [makeClip('c1', 'a1')];
    expect(withoutAssetClips(clips, 'a2')).toBe(clips);
  });

  it('prunes clips referencing a deleted asset across active tracks, undo history, and sibling scenes', () => {
    const keep = makeClip('keep', 'asset-keep');
    const orphanA = makeClip('orphan-a', 'asset-del');
    const orphanB = makeClip('orphan-b', 'asset-del');
    const state = {
      audioTracks: [keep, orphanA],
      historyPast: [{ audioTracks: [orphanA] }, { audioTracks: [keep] }],
      historyFuture: [{ audioTracks: [keep, orphanA] }],
      project: {
        activeSceneId: 'scene-1',
        scenes: [
          emptyScene('scene-1', [keep, orphanA]),
          emptyScene('scene-2', [orphanB, keep]),
        ],
      },
    };

    const { removed, patch } = pruneDeletedAssetClips(state, 'asset-del');
    expect(removed).toBe(2);
    expect(patch.audioTracks).toEqual([keep]);
    expect(patch.historyPast?.[0].audioTracks).toEqual([]);
    expect(patch.historyPast?.[1]).toBe(state.historyPast[1]);
    expect(patch.historyFuture?.[0].audioTracks).toEqual([keep]);
    expect(patch.project?.scenes?.[0].audioTracks).toEqual([keep]);
    expect(patch.project?.scenes?.[1].audioTracks).toEqual([keep]);
  });
});
