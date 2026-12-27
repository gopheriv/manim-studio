import type { AudioClip, TimeRange } from '../types';

/**
 * One playback clock for the whole editor. In live mode (Fast geometry, or no rendered video) it advances the playhead
 * itself and plays the project's audio clips through Web Audio; in media mode it follows the rendered MP4 (which has
 * its audio muxed) using `requestVideoFrameCallback`, falling back to `timeupdate`. Loop in/out, frame stepping,
 * playback rate and narration markers work the same in both modes.
 *
 * The playhead has a separate external store from the controls snapshot, so components that
 * only show play state do not re-render every frame.
 */

export type TransportClock = {
  now: () => number;
  requestFrame: (callback: () => void) => number;
  cancelFrame: (handle: number) => void;
};

export type TransportMarker = { id: string; time: number; label: string };

export type TransportLoop = { in: number; out: number; enabled: boolean };

export type TransportSnapshot = {
  playing: boolean;
  mode: 'live' | 'media';
  duration: number;
  frameRate: number;
  playbackRate: number;
  loop: TransportLoop;
  markers: TransportMarker[];
};

/** Plays audio clips against transport time. Implemented with Web Audio in the browser and faked in tests. */
export type TransportAudio = {
  start: (clips: ReadonlyArray<AudioClip>, time: number, rate: number, until: number | null) => void;
  stop: () => void;
  dispose: () => void;
};

type VideoFrameCallback = (now: number, metadata: { mediaTime?: number }) => void;

/** The parts of HTMLVideoElement the transport drives, so tests can pass a plain object. */
export type TransportMedia = {
  currentTime: number;
  readonly duration: number;
  readonly paused: boolean;
  playbackRate: number;
  play: () => Promise<void> | void;
  pause: () => void;
  addEventListener: (type: string, listener: () => void) => void;
  removeEventListener: (type: string, listener: () => void) => void;
  requestVideoFrameCallback?: (callback: VideoFrameCallback) => number;
  cancelVideoFrameCallback?: (handle: number) => void;
};

export const MIN_PLAYBACK_RATE = 0.25;
export const MAX_PLAYBACK_RATE = 4;
const TIME_EPSILON = 1e-6;

const defaultClock: TransportClock = {
  now: () => (typeof performance !== 'undefined' ? performance.now() : Date.now()),
  requestFrame: (callback) => (typeof requestAnimationFrame !== 'undefined'
    ? requestAnimationFrame(() => callback())
    : setTimeout(callback, 16) as unknown as number),
  cancelFrame: (handle) => {
    if (typeof cancelAnimationFrame !== 'undefined') cancelAnimationFrame(handle);
    else clearTimeout(handle);
  },
};

function round(value: number): number {
  return Math.round(value * 1e6) / 1e6;
}

export function clampTime(time: number, duration: number): number {
  if (!Number.isFinite(time)) return 0;
  return Math.min(Math.max(0, time), Math.max(0, duration));
}

/** The time `frames` frames away from `time`, snapped to the frame grid and kept inside the scene. */
export function frameStepTime(time: number, frames: number, frameRate: number, duration: number): number {
  const fps = frameRate > 0 ? frameRate : 30;
  const lastFrame = Math.floor(Math.max(0, duration) * fps + TIME_EPSILON);
  const frame = Math.min(lastFrame, Math.max(0, Math.round(time * fps) + Math.trunc(frames)));
  return round(frame / fps);
}

function activeLoop(loop: TransportLoop): boolean {
  return loop.enabled && loop.out - loop.in > TIME_EPSILON;
}

/** Advances playback by `elapsed` wall seconds, wrapping inside an enabled loop or stopping at the end. */
export function advancePlayback({ time, elapsed, rate, duration, loop }: {
  time: number;
  elapsed: number;
  rate: number;
  duration: number;
  loop: TransportLoop;
}): { time: number; wrapped: boolean; ended: boolean } {
  const next = time + Math.max(0, elapsed) * rate;
  if (activeLoop(loop) && time < loop.out + TIME_EPSILON) {
    if (next >= loop.out) {
      const span = loop.out - loop.in;
      return { time: round(loop.in + ((next - loop.in) % span)), wrapped: true, ended: false };
    }
    return { time: round(next), wrapped: false, ended: false };
  }
  if (next >= duration) return { time: round(Math.max(0, duration)), wrapped: false, ended: true };
  return { time: round(next), wrapped: false, ended: false };
}

/**
 * How a clip plays from transport `time`: wait `delay` transport seconds, then play `length` seconds of the file from
 * `offset`. Null when the clip is muted or already over. `until` cuts the clip at a loop end.
 */
export function clipPlayback(clip: AudioClip, time: number, until: number | null = null): {
  delay: number;
  offset: number;
  length: number;
} | null {
  if (clip.muted || clip.duration <= 0) return null;
  const end = until === null ? clip.start + clip.duration : Math.min(clip.start + clip.duration, until);
  const from = Math.max(time, clip.start);
  if (from >= end - TIME_EPSILON) return null;
  return {
    delay: round(Math.max(0, clip.start - time)),
    offset: round(Math.max(0, clip.trimStart) + Math.max(0, time - clip.start)),
    length: round(end - from),
  };
}

/** Clip gain at transport `time`: volume shaped by linear fade in/out, 0 outside the clip or when muted. */
export function clipGain(clip: AudioClip, time: number): number {
  const end = clip.start + clip.duration;
  if (clip.muted || time < clip.start || time > end) return 0;
  let gain = Math.max(0, clip.volume);
  if (clip.fadeIn > 0 && time - clip.start < clip.fadeIn) gain *= (time - clip.start) / clip.fadeIn;
  if (clip.fadeOut > 0 && end - time < clip.fadeOut) gain *= (end - time) / clip.fadeOut;
  return Math.max(0, gain);
}

/** Last moment anything plays: the end of the timeline or of the last audio clip. */
export function compositionDuration(timelineEnd: number, clips: ReadonlyArray<AudioClip>): number {
  return Math.max(timelineEnd, ...clips.map((clip) => clip.start + clip.duration), 0);
}

let markerCounter = 0;

export class StudioTransport {
  private snapshot: TransportSnapshot = {
    playing: false,
    mode: 'live',
    duration: 0,
    frameRate: 30,
    playbackRate: 1,
    loop: { in: 0, out: 0, enabled: false },
    markers: [],
  };
  private time = 0;
  private sceneEnd = 0;
  private readonly listeners = new Set<() => void>();
  private readonly timeListeners = new Set<() => void>();
  private readonly clock: TransportClock;
  private audio: TransportAudio | null;
  private clips: ReadonlyArray<AudioClip> = [];
  private frameHandle: number | null = null;
  private lastNow = 0;
  private media: TransportMedia | null = null;
  /** The seconds of the timeline the media shows, when it does not show all of it. */
  private part: TimeRange | null = null;
  private mediaFrameHandle: number | null = null;
  private readonly mediaListeners: Array<[string, () => void]> = [];

  constructor({ clock = defaultClock, audio = null }: { clock?: TransportClock; audio?: TransportAudio | null } = {}) {
    this.clock = clock;
    this.audio = audio;
  }

  subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener);
    return () => { this.listeners.delete(listener); };
  };

  getSnapshot = (): TransportSnapshot => this.snapshot;

  getTime = (): number => this.time;

  subscribeTime = (listener: () => void): (() => void) => {
    this.timeListeners.add(listener);
    return () => { this.timeListeners.delete(listener); };
  };

  setAudio(audio: TransportAudio | null): void {
    if (this.audio === audio) return;
    this.audio?.stop();
    this.audio = audio;
    this.restartAudio();
  }

  private update(patch: Partial<TransportSnapshot>): void {
    const next = { ...this.snapshot, ...patch };
    const keys = Object.keys(patch) as Array<keyof TransportSnapshot>;
    if (keys.every((key) => next[key] === this.snapshot[key])) return;
    this.snapshot = next;
    for (const listener of this.listeners) listener();
  }

  private emitTime(time: number): void {
    if (this.time === time) return;
    this.time = time;
    for (const listener of this.timeListeners) listener();
  }

  /** The end of the scene, or of the timeline from a moment after the scene. */
  private endFrom(time: number): number {
    return time < this.sceneEnd - TIME_EPSILON ? this.sceneEnd : this.snapshot.duration;
  }

  private loopUntil(): number | null {
    return activeLoop(this.snapshot.loop) && this.time < this.snapshot.loop.out ? this.snapshot.loop.out : null;
  }

  private restartAudio(): void {
    if (!this.snapshot.playing || this.media) return;
    this.audio?.stop();
    this.audio?.start(this.clips, this.time, this.snapshot.playbackRate, this.loopUntil());
  }

  private schedule(): void {
    if (this.frameHandle !== null) return;
    this.frameHandle = this.clock.requestFrame(this.tick);
  }

  private cancelTick(): void {
    if (this.frameHandle !== null) this.clock.cancelFrame(this.frameHandle);
    this.frameHandle = null;
  }

  private tick = (): void => {
    this.frameHandle = null;
    if (!this.snapshot.playing || this.media) return;
    const now = this.clock.now();
    const elapsed = (now - this.lastNow) / 1000;
    this.lastNow = now;
    const result = advancePlayback({
      time: this.time,
      elapsed,
      rate: this.snapshot.playbackRate,
      duration: this.endFrom(this.time),
      loop: this.snapshot.loop,
    });
    this.emitTime(result.time);
    if (result.ended) {
      this.audio?.stop();
      this.update({ playing: false });
      return;
    }
    if (result.wrapped) this.restartAudio();
    this.schedule();
  };

  play(): void {
    if (this.snapshot.playing) return;
    const { loop, duration } = this.snapshot;
    if (activeLoop(loop) && (this.time < loop.in - TIME_EPSILON || this.time >= loop.out - TIME_EPSILON)) {
      this.emitTime(loop.in);
    } else if (!activeLoop(loop) && this.time >= (this.media ? duration : this.sceneEnd) - TIME_EPSILON) {
      this.emitTime(0);
    }
    if (this.media && this.outsidePart(this.time)) this.leaveMedia();
    if (this.media) {
      const media = this.media;
      media.currentTime = this.toMedia(this.time);
      media.playbackRate = this.snapshot.playbackRate;
      this.update({ playing: true });
      void Promise.resolve(media.play()).catch(() => {
        if (this.media === media && media.paused) this.update({ playing: false });
      });
      this.watchMediaFrames();
      return;
    }
    this.lastNow = this.clock.now();
    this.update({ playing: true });
    this.audio?.start(this.clips, this.time, this.snapshot.playbackRate, this.loopUntil());
    this.schedule();
  }

  pause(): void {
    this.cancelTick();
    this.audio?.stop();
    if (this.media && !this.media.paused) this.media.pause();
    this.update({ playing: false });
  }

  toggle(): void {
    if (this.snapshot.playing) this.pause();
    else this.play();
  }

  seek = (time: number): void => {
    const target = round(clampTime(time, this.snapshot.duration));
    if (this.media && this.outsidePart(target)) {
      this.emitTime(target);
      this.attachMedia(null);
      return;
    }
    if (this.media) this.media.currentTime = this.toMedia(target);
    this.emitTime(target);
    if (this.snapshot.playing && !this.media) {
      this.lastNow = this.clock.now();
      this.restartAudio();
    }
  };

  stepFrames(frames: number): void {
    this.pause();
    this.seek(frameStepTime(this.time, frames, this.snapshot.frameRate, this.snapshot.duration));
  }

  setPlaybackRate(rate: number): void {
    const next = Math.min(MAX_PLAYBACK_RATE, Math.max(MIN_PLAYBACK_RATE, Number.isFinite(rate) ? rate : 1));
    if (next === this.snapshot.playbackRate) return;
    this.update({ playbackRate: next });
    if (this.media) this.media.playbackRate = next;
    this.lastNow = this.clock.now();
    this.restartAudio();
  }

  /** `end`: when the scene is over, if the timeline shows more than that. Play stops there, and starts again from there on. */
  setDuration(duration: number, end = duration): void {
    this.sceneEnd = end > 0 ? Math.min(end, duration) : duration;
    const next = Math.max(0, Number.isFinite(duration) ? duration : 0);
    const { loop } = this.snapshot;
    const clampedLoop = loop.out > next ? { ...loop, out: next, in: Math.min(loop.in, next) } : loop;
    this.update({ duration: next, loop: clampedLoop });
  }

  setFrameRate(frameRate: number): void {
    this.update({ frameRate: frameRate > 0 && Number.isFinite(frameRate) ? frameRate : 30 });
  }

  setLoopIn(time = this.time): void {
    const start = round(clampTime(time, this.snapshot.duration));
    const out = this.snapshot.loop.out > start + TIME_EPSILON ? this.snapshot.loop.out : this.endFrom(start);
    this.update({ loop: { in: start, out, enabled: out > start } });
    this.restartAudio();
  }

  setLoopOut(time = this.time): void {
    const end = round(clampTime(time, this.snapshot.duration));
    const start = this.snapshot.loop.in < end - TIME_EPSILON ? this.snapshot.loop.in : 0;
    this.update({ loop: { in: start, out: end, enabled: end > start } });
    this.restartAudio();
  }

  setLoopEnabled(enabled: boolean): void {
    const { loop, duration } = this.snapshot;
    const ready = loop.out - loop.in > TIME_EPSILON ? loop : { in: 0, out: duration, enabled };
    this.update({ loop: { ...ready, enabled: enabled && ready.out - ready.in > TIME_EPSILON } });
    this.restartAudio();
  }

  clearLoop(): void {
    this.update({ loop: { in: 0, out: 0, enabled: false } });
    this.restartAudio();
  }

  /** Adds a narration marker at `time` (the playhead by default); an existing marker on that frame is returned. */
  addMarker(time = this.time, label?: string): TransportMarker {
    const at = round(clampTime(time, this.snapshot.duration));
    const halfFrame = 0.5 / Math.max(1, this.snapshot.frameRate);
    const existing = this.snapshot.markers.find((marker) => Math.abs(marker.time - at) <= halfFrame);
    if (existing) return existing;
    markerCounter += 1;
    const marker = { id: `marker-${markerCounter}`, time: at, label: label ?? `Marker ${this.snapshot.markers.length + 1}` };
    this.update({ markers: [...this.snapshot.markers, marker].sort((left, right) => left.time - right.time) });
    return marker;
  }

  removeMarker(id: string): void {
    if (!this.snapshot.markers.some((marker) => marker.id === id)) return;
    this.update({ markers: this.snapshot.markers.filter((marker) => marker.id !== id) });
  }

  setAudioClips(clips: ReadonlyArray<AudioClip>): void {
    if (clips === this.clips) return;
    this.clips = clips;
    this.restartAudio();
  }

  private toMedia(time: number): number {
    return Math.max(0, round(time - (this.part?.start ?? 0)));
  }

  private fromMedia(time: number): number {
    return time + (this.part?.start ?? 0);
  }

  private outsidePart(time: number): boolean {
    const slack = 0.5 / Math.max(1, this.snapshot.frameRate);
    return this.part !== null && (time < this.part.start - slack || time > this.part.end + slack);
  }

  private leaveMedia(): void {
    this.detachMedia();
    this.update({ mode: 'live' });
  }

  /**
   * Makes a rendered video the clock (or returns to live mode with null). A video of only a part of the timeline is
   * the clock inside that part; outside it the transport goes on by itself.
   */
  attachMedia(media: TransportMedia | null, part: TimeRange | null = null): void {
    if (media === this.media) return;
    const wasPlaying = this.snapshot.playing;
    // Starting playback on a still may mount the MP4 for the first time, and a change of view removes it. Transfer
    // the play intent instead of adopting a new element's paused state or stopping.
    const handOff = wasPlaying && (this.media === null || media === null);
    if (wasPlaying) this.pause();
    this.detachMedia();
    this.media = media;
    this.part = media ? part : null;
    if (media) {
      const syncPlay = () => {
        if (this.media !== media) return;
        this.update({ playing: true });
        this.watchMediaFrames();
      };
      const syncPause = () => {
        if (this.media !== media) return;
        this.update({ playing: false });
      };
      const syncTime = () => {
        if (this.media !== media) return;
        this.onMediaTime(this.fromMedia(media.currentTime));
      };
      const syncEnd = () => {
        if (this.media === media) this.onMediaEnd();
      };
      this.mediaListeners.push(['play', syncPlay], ['pause', syncPause], ['ended', syncEnd], ['timeupdate', syncTime]);
      for (const [type, listener] of this.mediaListeners) media.addEventListener(type, listener);
      media.playbackRate = this.snapshot.playbackRate;
    }
    this.update({ mode: media ? 'media' : 'live', playing: media ? !media.paused : false });
    if (handOff && !this.snapshot.playing) this.play();
  }

  private detachMedia(): void {
    const media = this.media;
    if (!media) return;
    if (this.mediaFrameHandle !== null) media.cancelVideoFrameCallback?.(this.mediaFrameHandle);
    this.mediaFrameHandle = null;
    for (const [type, listener] of this.mediaListeners) media.removeEventListener(type, listener);
    this.mediaListeners.length = 0;
    this.media = null;
    this.part = null;
  }

  private watchMediaFrames(): void {
    const media = this.media;
    if (!media?.requestVideoFrameCallback || this.mediaFrameHandle !== null) return;
    const onFrame: VideoFrameCallback = (_now, metadata) => {
      this.mediaFrameHandle = null;
      if (this.media !== media) return;
      this.onMediaTime(this.fromMedia(metadata.mediaTime ?? media.currentTime));
      if (!media.paused) this.mediaFrameHandle = media.requestVideoFrameCallback!(onFrame);
    };
    this.mediaFrameHandle = media.requestVideoFrameCallback(onFrame);
  }

  private onMediaTime(time: number): void {
    const media = this.media;
    if (!media) return;
    const { loop } = this.snapshot;
    if (activeLoop(loop) && !media.paused && time >= loop.out - TIME_EPSILON && this.time < loop.out) {
      this.seek(loop.in);
      return;
    }
    if (Math.abs(time - this.time) > TIME_EPSILON) this.emitTime(round(time));
  }

  /** The last frame was shown: go round the loop, go on after the part the video shows, or stop. */
  private onMediaEnd(): void {
    const { loop, duration, frameRate } = this.snapshot;
    const frame = 1 / Math.max(1, frameRate);
    const length = this.media?.duration;
    const end = this.part?.end ?? (length !== undefined && Number.isFinite(length) ? length : duration);
    this.update({ playing: false });
    if (activeLoop(loop) && this.time >= loop.in && loop.out > end - frame && loop.out <= end + frame) {
      this.seek(loop.in);
      this.play();
    } else if (this.part && end < duration - frame) {
      this.emitTime(round(end));
      this.leaveMedia();
      this.play();
    }
  }

  /** Stops playback and releases audio and media. The transport stays usable (React may mount it again). */
  dispose(): void {
    this.pause();
    this.detachMedia();
    this.update({ mode: 'live' });
    this.audio?.dispose();
  }
}

type AudioContextLike = AudioContext;

const WAKE_CHECK_MS = 5;
const WAKE_LIMIT_MS = 3000;
const STEADY_MS = 40;
const STEADY_SLACK_MS = 15;

/**
 * Waits until the clock of the sound card keeps pace with the playhead's clock. The browser says "running" up to a
 * quarter of a second before that, and the first ticks can be followed by another pause.
 */
async function wakeUp(context: AudioContextLike, now: () => number): Promise<void> {
  if (context.state !== 'suspended' && context.currentTime > 0) return;
  await context.resume().catch(() => undefined);
  let since = now();
  let from = context.currentTime;
  for (let waited = 0; waited < WAKE_LIMIT_MS; waited += WAKE_CHECK_MS) {
    await new Promise((resolve) => setTimeout(resolve, WAKE_CHECK_MS));
    const passed = now() - since;
    if (passed < STEADY_MS) continue;
    if ((context.currentTime - from) * 1000 >= passed - STEADY_SLACK_MS) return;
    since = now();
    from = context.currentTime;
  }
}

/**
 * Web Audio playback of project audio clips. Buffers are fetched once per asset; each `start` schedules every audible
 * clip from the transport time with its trim, volume and fades, at the playback rate.
 */
export class WebAudioClipPlayer implements TransportAudio {
  private context: AudioContextLike | null = null;
  private readonly buffers = new Map<string, Promise<AudioBuffer | null>>();
  private sources: AudioScheduledSourceNode[] = [];
  private awake: Promise<void> | null = null;
  private generation = 0;
  private resolveUrl: ((assetId: string) => string | null) | null;
  private readonly createContext: () => AudioContextLike | null;
  private readonly now: () => number;

  constructor(
    resolveUrl: ((assetId: string) => string | null) | null = null,
    createContext: () => AudioContextLike | null = () => {
      const Context = typeof window !== 'undefined'
        ? window.AudioContext ?? (window as unknown as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext
        : undefined;
      return Context ? new Context() : null;
    },
    now: () => number = defaultClock.now,
  ) {
    this.resolveUrl = resolveUrl;
    this.createContext = createContext;
    this.now = now;
  }

  setSource(resolveUrl: ((assetId: string) => string | null) | null): void {
    if (resolveUrl === this.resolveUrl) return;
    this.resolveUrl = resolveUrl;
    this.buffers.clear();
  }

  private load(context: AudioContextLike, assetId: string): Promise<AudioBuffer | null> {
    const url = this.resolveUrl?.(assetId);
    if (!url) return Promise.resolve(null);
    let pending = this.buffers.get(url);
    if (!pending) {
      pending = fetch(url, { credentials: 'same-origin' })
        .then((response) => (response.ok ? response.arrayBuffer() : Promise.reject(new Error(String(response.status)))))
        .then((data) => context.decodeAudioData(data))
        .catch(() => {
          this.buffers.delete(url);
          return null;
        });
      this.buffers.set(url, pending);
    }
    return pending;
  }

  start(clips: ReadonlyArray<AudioClip>, time: number, rate: number, until: number | null): void {
    // Opening the sound card below can take a tenth of a second, and the playhead does not wait for it.
    const startedAt = this.now();
    this.stop();
    const audible = clips.filter((clip) => clipPlayback(clip, time, until) !== null);
    if (!audible.length) return;
    this.context ??= this.createContext();
    const context = this.context;
    if (!context) return;
    // The sound card's clock stands still until it is awake, so the playhead's clock counts here.
    this.awake ??= wakeUp(context, this.now);
    const awake = this.awake;
    const generation = this.generation;
    for (const clip of audible) {
      void Promise.all([this.load(context, clip.assetId), awake]).then(([buffer]) => {
        if (!buffer || generation !== this.generation) return;
        // Buffers can arrive after playback started: schedule from where the transport is now.
        const now = time + ((this.now() - startedAt) / 1000) * rate;
        const plan = clipPlayback(clip, now, until);
        if (!plan) return;
        const source = context.createBufferSource();
        const gain = context.createGain();
        source.buffer = buffer;
        source.playbackRate.value = rate;
        source.connect(gain).connect(context.destination);
        const contextAt = (transportTime: number) => context.currentTime + Math.max(0, (transportTime - now) / rate);
        const begin = contextAt(now + plan.delay);
        gain.gain.setValueAtTime(clipGain(clip, now + plan.delay), begin);
        const end = clip.start + clip.duration;
        const fadeInEnd = clip.start + clip.fadeIn;
        if (clip.fadeIn > 0 && fadeInEnd > now + plan.delay) gain.gain.linearRampToValueAtTime(clip.volume, contextAt(fadeInEnd));
        const fadeOutStart = end - clip.fadeOut;
        if (clip.fadeOut > 0) {
          if (fadeOutStart > now + plan.delay) gain.gain.setValueAtTime(clipGain(clip, fadeOutStart), contextAt(fadeOutStart));
          gain.gain.linearRampToValueAtTime(0, contextAt(end));
        }
        source.start(begin, plan.offset, plan.length);
        this.sources.push(source);
        source.onended = () => { this.sources = this.sources.filter((item) => item !== source); };
      });
    }
  }

  stop(): void {
    this.generation += 1;
    for (const source of this.sources) {
      try {
        source.stop();
      } catch {
        // Already stopped.
      }
      source.disconnect();
    }
    this.sources = [];
  }

  dispose(): void {
    this.stop();
    const context = this.context;
    this.context = null;
    this.awake = null;
    if (context && context.state !== 'closed') void context.close().catch(() => undefined);
  }
}
