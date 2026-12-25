import type { AudioClip, TimelineEvent } from '../types';

/** A spoken word in scene time. */
export type SpokenWord = { text: string; start: number; end: number; clipId: string };

const PAUSE: Record<string, number> = { ',': 1.5, ';': 2, ':': 2, '.': 3, '!': 3, '?': 3, '…': 3 };
const LOUD = 0.12;

/** How long a word takes to say, relative to the others: its letters, plus a pause after punctuation. */
function weights(caption: string): Array<{ text: string; spoken: number; pause: number }> {
  return caption.trim().split(/\s+/).filter(Boolean).map((raw) => {
    const text = raw.replace(/^[^\p{L}\p{N}]+|[^\p{L}\p{N}]+$/gu, '');
    return { text, spoken: Math.max(1, [...text].length) + 1, pause: PAUSE[raw.at(-1) ?? ''] ?? 0 };
  }).filter((word) => word.text);
}

/**
 * Word times estimated from a clip's caption. The app has no word timings from the voice engine, so each word gets a
 * share of the speech by its length. With `peaks` (loudness of the audible part, evenly spaced) silence takes no words.
 */
export function estimateWords(clip: AudioClip, peaks?: readonly number[]): SpokenWord[] {
  const words = weights(clip.captionText ?? '');
  if (!words.length || !(clip.duration > 0)) return [];
  const loudest = peaks?.length ? Math.max(...peaks) : 0;
  const loud = loudest > 0 ? peaks!.map((peak) => (peak >= loudest * LOUD ? 1 : 0)) : [1];
  const voiced = loud.reduce<number>((sum, value) => sum + value, 0);
  /** Clip time at which a share (0 to 1) of the voiced sound has passed. */
  const at = (share: number, end: boolean) => {
    const target = share * voiced;
    let passed = 0;
    for (let index = 0; index < loud.length; index++) {
      const next = passed + loud[index];
      if (loud[index] && (end ? next >= target - 1e-9 : next > target + 1e-9)) return ((index + (target - passed)) / loud.length) * clip.duration;
      passed = next;
    }
    return clip.duration;
  };
  // With real loudness the pauses are already in the sound.
  const pauseScale = peaks?.length ? 0 : 1;
  const total = words.reduce((sum, word, index) => sum + word.spoken + (index < words.length - 1 ? word.pause * pauseScale : 0), 0);
  let passed = 0;
  return words.map((word) => {
    const start = clip.start + at(passed / total, false);
    passed += word.spoken;
    const end = clip.start + at(Math.min(1, passed / total), true);
    passed += word.pause * pauseScale;
    return { text: word.text, start: round(start), end: round(Math.max(start, end)), clipId: clip.id };
  });
}

const round = (value: number) => Math.round(value * 100) / 100;

export function voiceClips(clips: readonly AudioClip[]): AudioClip[] {
  return clips.filter((clip) => clip.kind === 'voiceover').sort((left, right) => left.start - right.start);
}

export function wordAt(words: readonly SpokenWord[], time: number): SpokenWord | null {
  return words.find((word) => time >= word.start && time < word.end) ?? null;
}

export function wordStartingAt(words: readonly SpokenWord[], time: number): SpokenWord | null {
  return words.find((word) => Math.abs(word.start - time) < 0.005) ?? null;
}

/** The next (or previous) word start after a time, for stepping an animation from word to word. */
export function neighbourWord(words: readonly SpokenWord[], time: number, direction: 1 | -1): SpokenWord | null {
  return direction > 0
    ? words.find((word) => word.start > time + 0.005) ?? null
    : [...words].reverse().find((word) => word.start < time - 0.005) ?? null;
}

export type SnapTarget = { time: number; word: string | null };

/** The nearest word start or clip edge within `reach` seconds. A word wins a tie. */
export function snapTime(value: number, reach: number, words: readonly SpokenWord[], events: readonly TimelineEvent[], ignoreId?: string): SnapTarget | null {
  let best: SnapTarget | null = null;
  let distance = reach;
  const consider = (time: number, word: string | null) => {
    const gap = Math.abs(time - value) - (word ? 0.001 : 0);
    if (gap <= distance) { best = { time, word }; distance = gap - 1e-9; }
  };
  for (const word of words) consider(word.start, word.text);
  for (const event of events) {
    if (event.id === ignoreId) continue;
    consider(event.start, null);
    consider(round(event.start + event.duration), null);
  }
  return best;
}
