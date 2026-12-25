import type { AudioClip, TimelineEvent } from './types';

/** Like the renderer: sound that ends this little after the animation is no reason to hold a picture. */
const TOLERANCE_SECONDS = 0.05;

/** How long the last picture stays because the sound outlasts the animation. Sound is never cut off. */
export function heldSeconds(timeline: readonly Pick<TimelineEvent, 'start' | 'duration'>[], clips: readonly Pick<AudioClip, 'start' | 'duration' | 'muted'>[]): number {
  if (!timeline.length) return 0;
  const drawn = Math.max(...timeline.map((event) => event.start + event.duration));
  const heard = Math.max(0, ...clips.filter((clip) => !clip.muted).map((clip) => clip.start + clip.duration));
  return heard > drawn + TOLERANCE_SECONDS ? heard - drawn : 0;
}
