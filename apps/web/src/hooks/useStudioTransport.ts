import { useCallback, useEffect, useState, useSyncExternalStore } from 'react';
import { api } from '../api';
import { type StudioTransport, WebAudioClipPlayer, type TransportSnapshot } from '../transport/studioTransport';
import type { PlayheadSource } from './usePlayheadTime';
import type { AudioClip } from '../types';

export type StudioTransportControls = {
  state: TransportSnapshot;
  clock: PlayheadSource;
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
 * Connects the control snapshot and scene audio to React without subscribing the workspace to frame ticks.
 */
export function useStudioTransport({
  projectId,
  sceneId,
  duration,
  sceneEnd,
  frameRate,
  audioTracks,
  transport,
}: {
  projectId: string | null;
  sceneId: string;
  duration: number;
  /** When the last animation or sound is over; `duration` can be longer. */
  sceneEnd: number;
  frameRate: number;
  audioTracks: AudioClip[];
  transport: StudioTransport;
}): StudioTransportControls {
  const [audioPlayer] = useState(() => new WebAudioClipPlayer());
  const state = useSyncExternalStore(transport.subscribe, transport.getSnapshot);

  useEffect(() => {
    transport.setAudio(audioPlayer);
    return () => transport.dispose();
  }, [audioPlayer, transport]);

  useEffect(() => {
    audioPlayer.setSource(projectId ? (assetId) => api.assetUrl(projectId, assetId) : null);
  }, [audioPlayer, projectId]);

  useEffect(() => {
    transport.setDuration(duration, sceneEnd);
  }, [duration, sceneEnd, transport]);

  useEffect(() => {
    transport.setFrameRate(frameRate);
  }, [frameRate, transport]);

  useEffect(() => {
    transport.setAudioClips(audioTracks);
  }, [audioTracks, transport]);

  useEffect(() => {
    transport.pause();
  }, [sceneId, transport]);

  const play = useCallback(() => transport.play(), [transport]);
  const pause = useCallback(() => transport.pause(), [transport]);
  const toggle = useCallback(() => transport.toggle(), [transport]);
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
    seek: transport.seek,
    clock: transport,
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
