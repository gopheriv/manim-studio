import { useCallback, useEffect, useState, useSyncExternalStore, type RefObject } from 'react';
import { api } from '../api';
import { StudioTransport, WebAudioClipPlayer, type TransportSnapshot } from '../transport/studioTransport';
import type { AudioClip } from '../types';

export type StudioTransportControls = {
  state: TransportSnapshot;
  play: () => void;
  pause: () => void;
  toggle: () => void;
  seek: (time: number) => void;
  stepFrames: (frames: number) => void;
  setPlaybackRate: (rate: number) => void;
  setLoopIn: (time?: number) => void;
  setLoopOut: (time?: number) => void;
  setLoopEnabled: (enabled: boolean) => void;
  clearLoop: () => void;
  addMarker: (time?: number, label?: string) => void;
  removeMarker: (id: string) => void;
};

/**
 * Connects one StudioTransport (and its Web Audio clip player) to React state, the scene's audio clips and, when a
 * rendered MP4 is showing, the preview video element.
 */
export function useStudioTransport({
  projectId,
  sceneId,
  duration,
  frameRate,
  audioTracks,
  playheadTime,
  setPlayheadTime,
  previewVideoRef,
  mediaActive,
  mediaKey,
}: {
  projectId: string | null;
  sceneId: string;
  duration: number;
  frameRate: number;
  audioTracks: AudioClip[];
  playheadTime: number;
  setPlayheadTime: (time: number) => void;
  previewVideoRef: RefObject<HTMLVideoElement | null>;
  mediaActive: boolean;
  mediaKey: string | null;
}): StudioTransportControls {
  const [audioPlayer] = useState(() => new WebAudioClipPlayer());
  const [transport] = useState(() => new StudioTransport({ audio: audioPlayer }));
  const state = useSyncExternalStore(transport.subscribe, transport.getSnapshot);

  useEffect(() => {
    transport.setAudio(audioPlayer);
    return () => transport.dispose();
  }, [audioPlayer, transport]);

  useEffect(() => {
    audioPlayer.setSource(projectId ? (assetId) => api.assetUrl(projectId, assetId) : null);
  }, [audioPlayer, projectId]);

  useEffect(() => {
    transport.setTimeListener(setPlayheadTime);
    return () => transport.setTimeListener(null);
  }, [setPlayheadTime, transport]);

  useEffect(() => {
    transport.setDuration(duration);
  }, [duration, transport]);

  useEffect(() => {
    transport.setFrameRate(frameRate);
  }, [frameRate, transport]);

  useEffect(() => {
    transport.setAudioClips(audioTracks);
  }, [audioTracks, transport]);

  useEffect(() => {
    transport.syncTime(playheadTime);
  }, [playheadTime, transport]);

  useEffect(() => {
    transport.pause();
  }, [sceneId, transport]);

  useEffect(() => {
    transport.attachMedia(mediaActive ? previewVideoRef.current : null);
    return () => transport.attachMedia(null);
  }, [mediaActive, mediaKey, previewVideoRef, transport]);

  const play = useCallback(() => transport.play(), [transport]);
  const pause = useCallback(() => transport.pause(), [transport]);
  const toggle = useCallback(() => transport.toggle(), [transport]);
  const seek = useCallback((time: number) => transport.seek(time), [transport]);
  const stepFrames = useCallback((frames: number) => transport.stepFrames(frames), [transport]);
  const setPlaybackRate = useCallback((rate: number) => transport.setPlaybackRate(rate), [transport]);
  const setLoopIn = useCallback((time?: number) => transport.setLoopIn(time), [transport]);
  const setLoopOut = useCallback((time?: number) => transport.setLoopOut(time), [transport]);
  const setLoopEnabled = useCallback((enabled: boolean) => transport.setLoopEnabled(enabled), [transport]);
  const clearLoop = useCallback(() => transport.clearLoop(), [transport]);
  const addMarker = useCallback((time?: number, label?: string) => { transport.addMarker(time, label); }, [transport]);
  const removeMarker = useCallback((id: string) => transport.removeMarker(id), [transport]);

  return {
    state,
    play,
    pause,
    toggle,
    seek,
    stepFrames,
    setPlaybackRate,
    setLoopIn,
    setLoopOut,
    setLoopEnabled,
    clearLoop,
    addMarker,
    removeMarker,
  };
}
