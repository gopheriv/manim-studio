import type { AudioClip, SceneDocument } from '../types';

/** Clips that still reference an existing project asset. Returns the same array when nothing was removed. */
export function withoutAssetClips(clips: AudioClip[], assetId: string): AudioClip[] {
  return clips.some((clip) => clip.assetId === assetId) ? clips.filter((clip) => clip.assetId !== assetId) : clips;
}

type AudioOwner = { audioTracks: AudioClip[] };

/**
 * Removes every clip that plays a deleted asset: from the open scene, from the undo/redo history (so undo cannot
 * restore a clip whose audio is gone) and from the project's other scenes. Objects without such clips are returned
 * unchanged so callers can tell whether anything was pruned.
 */
export function pruneDeletedAssetClips<
  State extends AudioOwner & {
    historyPast: AudioOwner[];
    historyFuture: AudioOwner[];
    project: { scenes?: SceneDocument[]; activeSceneId?: string | null } | null;
  },
>(state: State, assetId: string): { removed: number; patch: Partial<State> } {
  const audioTracks = withoutAssetClips(state.audioTracks, assetId);
  const removed = state.audioTracks.length - audioTracks.length;
  const pruneSnapshots = <Snapshot extends AudioOwner>(snapshots: Snapshot[]) => {
    let changed = false;
    const next = snapshots.map((snapshot) => {
      const tracks = withoutAssetClips(snapshot.audioTracks, assetId);
      if (tracks === snapshot.audioTracks) return snapshot;
      changed = true;
      return { ...snapshot, audioTracks: tracks };
    });
    return changed ? next : snapshots;
  };
  const historyPast = pruneSnapshots(state.historyPast);
  const historyFuture = pruneSnapshots(state.historyFuture);

  let otherSceneClips = 0;
  let scenes = state.project?.scenes;
  if (scenes?.some((scene) => scene.audioTracks?.some((clip) => clip.assetId === assetId))) {
    scenes = scenes.map((scene) => {
      if (!scene.audioTracks) return scene;
      const tracks = withoutAssetClips(scene.audioTracks, assetId);
      // The open scene's clips live in the editor state and are counted above.
      if (scene.id !== state.project?.activeSceneId) otherSceneClips += scene.audioTracks.length - tracks.length;
      return tracks === scene.audioTracks ? scene : { ...scene, audioTracks: tracks };
    });
  }

  const patch: Partial<State> = {};
  if (audioTracks !== state.audioTracks) patch.audioTracks = audioTracks;
  if (historyPast !== state.historyPast) patch.historyPast = historyPast as State['historyPast'];
  if (historyFuture !== state.historyFuture) patch.historyFuture = historyFuture as State['historyFuture'];
  if (state.project && scenes !== state.project.scenes) patch.project = { ...state.project, scenes } as State['project'];
  return { removed: removed + otherSceneClips, patch };
}
