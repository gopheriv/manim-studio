import { useMemo } from 'react';
import { useQueries } from '@tanstack/react-query';
import { api, browserAccountId } from '../api';
import type { AudioClip } from '../types';
import { estimateWords, voiceClips, type SpokenWord } from './words';

/** Fine enough to tell short words apart in a clip of about a minute. */
const VOICE_BARS = 600;

export type VoiceLine = { clip: AudioClip; peaks: number[] | null };
export type Voice = { lines: VoiceLine[]; words: SpokenWord[] };

/** The part of a file's loudness that a clip plays. */
export function audiblePeaks(peaks: readonly number[], fileDuration: number, clip: Pick<AudioClip, 'trimStart' | 'duration'>): number[] {
  if (!peaks.length || !(fileDuration > 0)) return [];
  const from = Math.floor((Math.max(0, clip.trimStart) / fileDuration) * peaks.length);
  const to = Math.ceil(((Math.max(0, clip.trimStart) + clip.duration) / fileDuration) * peaks.length);
  return peaks.slice(Math.min(from, peaks.length - 1), Math.max(from + 1, Math.min(to, peaks.length)));
}

/** The voice clips of the scene with their loudness and estimated words. */
export function useVoice(projectId: string | null, clips: AudioClip[]): Voice {
  const spoken = useMemo(() => voiceClips(clips), [clips]);
  const probes = useQueries({
    queries: spoken.map((clip) => ({
      queryKey: ['audio-probe', browserAccountId(), projectId, clip.assetId],
      queryFn: ({ signal }: { signal: AbortSignal }) => api.probeAudioAsset(projectId!, clip.assetId, signal, VOICE_BARS),
      enabled: projectId !== null,
      staleTime: Infinity,
      retry: false,
    })),
    combine: (results) => results.map((result) => result.data ?? null),
  });
  return useMemo(() => {
    const lines = spoken.map((clip, index): VoiceLine => {
      const probe = probes[index];
      return { clip, peaks: probe ? audiblePeaks(probe.peaks, probe.duration, clip) : null };
    });
    return {
      lines,
      words: lines.flatMap(({ clip, peaks }) => clip.muted ? [] : estimateWords(clip, peaks ?? undefined)).sort((left, right) => left.start - right.start),
    };
  }, [probes, spoken]);
}
