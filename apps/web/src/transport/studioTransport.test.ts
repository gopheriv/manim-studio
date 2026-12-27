import { describe, expect, it, vi } from 'vitest';
import type { AudioClip } from '../types';
import {
  advancePlayback,
  clipGain,
  clipPlayback,
  compositionDuration,
  frameStepTime,
  StudioTransport,
  WebAudioClipPlayer,
  type TransportAudio,
  type TransportClock,
  type TransportMedia,
} from './studioTransport';

const makeClip = (overrides: Partial<AudioClip> = {}): AudioClip => ({
  id: 'clip-1',
  label: 'Narration',
  kind: 'voiceover',
  assetId: 'asset-1',
  start: 1,
  trimStart: 0.5,
  duration: 3,
  volume: 0.8,
  fadeIn: 0.5,
  fadeOut: 0.5,
  muted: false,
  ...overrides,
});

function createManualClock() {
  let now = 0;
  let nextId = 1;
  const pending = new Map<number, () => void>();
  const clock: TransportClock = {
    now: () => now,
    requestFrame: (cb) => {
      const id = nextId++;
      pending.set(id, cb);
      return id;
    },
    cancelFrame: (id) => {
      pending.delete(id);
    },
  };
  return {
    clock,
    step(ms: number) {
      now += ms;
      const callbacks = Array.from(pending.values());
      pending.clear();
      for (const cb of callbacks) cb();
    },
    pendingCount: () => pending.size,
  };
}

function createFakeMedia(withVideoFrameCallback: boolean) {
  const listeners = new Map<string, Set<() => void>>();
  let nextHandle = 1;
  const vfc = new Map<number, (now: number, metadata: { mediaTime?: number }) => void>();
  const media: TransportMedia & {
    _paused: boolean;
    emit: (type: string) => void;
    fireFrame: (mediaTime: number) => void;
  } = {
    currentTime: 0,
    duration: 5,
    _paused: true,
    get paused() {
      return this._paused;
    },
    playbackRate: 1,
    play() {
      this._paused = false;
      this.emit('play');
    },
    pause() {
      this._paused = true;
      this.emit('pause');
    },
    addEventListener(type, listener) {
      const set = listeners.get(type) ?? new Set();
      set.add(listener);
      listeners.set(type, set);
    },
    removeEventListener(type, listener) {
      listeners.get(type)?.delete(listener);
    },
    emit(type) {
      for (const listener of listeners.get(type) ?? []) listener();
    },
    fireFrame(mediaTime) {
      this.currentTime = mediaTime;
      const callbacks = Array.from(vfc.values());
      vfc.clear();
      for (const cb of callbacks) cb(0, { mediaTime });
    },
    ...(withVideoFrameCallback
      ? {
          requestVideoFrameCallback: (cb) => {
            const id = nextHandle++;
            vfc.set(id, cb);
            return id;
          },
          cancelVideoFrameCallback: (id) => {
            vfc.delete(id);
          },
        }
      : {}),
  };
  return media;
}

describe('studio transport helpers', () => {
  it('steps cleanly on the frame grid and clamps to bounds', () => {
    expect(frameStepTime(0, 1, 30, 4)).toBeCloseTo(1 / 30, 5);
    expect(frameStepTime(0.5, 10, 30, 4)).toBeCloseTo(25 / 30, 5);
    expect(frameStepTime(0.01, -5, 30, 4)).toBe(0);
    expect(frameStepTime(3.99, 5, 30, 4)).toBe(4);
  });

  it('computes audio clip playback windows, fades, mute, and composition duration', () => {
    const clip = makeClip();
    expect(clipPlayback(clip, 0.25)).toEqual({ delay: 0.75, offset: 0.5, length: 3 });
    expect(clipPlayback(clip, 2, 3.5)).toEqual({ delay: 0, offset: 1.5, length: 1.5 });
    expect(clipPlayback(clip, 4.1)).toBeNull();
    expect(clipPlayback(makeClip({ muted: true }), 1.5)).toBeNull();

    expect(clipGain(clip, 0.5)).toBe(0);
    expect(clipGain(clip, 1.25)).toBeCloseTo(0.4, 5);
    expect(clipGain(clip, 2.5)).toBeCloseTo(0.8, 5);
    expect(clipGain(clip, 3.75)).toBeCloseTo(0.4, 5);
    expect(compositionDuration(2, [clip])).toBe(4);
  });

  it('wraps inside enabled loop bounds and stops at duration otherwise', () => {
    expect(advancePlayback({
      time: 2.8, elapsed: 0.5, rate: 1, duration: 5, loop: { in: 1, out: 3, enabled: true },
    })).toEqual({ time: 1.3, wrapped: true, ended: false });
    expect(advancePlayback({
      time: 4.7, elapsed: 0.5, rate: 1, duration: 5, loop: { in: 0, out: 0, enabled: false },
    })).toEqual({ time: 5, wrapped: false, ended: true });
  });
});

describe('StudioTransport', () => {
  it('notifies all mounted time readers without invalidating controls or seeking time backwards', () => {
    const manual = createManualClock();
    const transport = new StudioTransport({ clock: manual.clock });
    transport.setDuration(5);
    transport.play();
    const controls = transport.getSnapshot();
    const controlListener = vi.fn();
    const offControls = transport.subscribe(controlListener);
    const times: number[] = [];
    const offFirst = transport.subscribeTime(() => times.push(transport.getTime()));
    const second = vi.fn();
    const offSecond = transport.subscribeTime(second);

    for (let i = 0; i < 30; i++) manual.step(16);
    expect(times).toHaveLength(30);
    expect(times).toEqual([...times].sort((a, b) => a - b));
    expect(transport.getTime()).toBeCloseTo(0.48, 6);
    expect(transport.getSnapshot()).toBe(controls);
    expect(controlListener).not.toHaveBeenCalled();
    expect(second).toHaveBeenCalledTimes(30);

    offFirst();
    transport.seek(2);
    transport.seek(2);
    expect(times).toHaveLength(30);
    expect(second).toHaveBeenCalledTimes(31);
    offSecond();
    offControls();
    transport.dispose();
  });

  it('drives live playback, audio sync, looping, stepping, playback rate, and narration markers', () => {
    const manual = createManualClock();
    const audio: TransportAudio = {
      start: vi.fn(),
      stop: vi.fn(),
      dispose: vi.fn(),
    };
    const transport = new StudioTransport({ clock: manual.clock, audio });
    const times: number[] = [];
    transport.subscribeTime(() => times.push(transport.getTime()));
    transport.setDuration(4);
    transport.setFrameRate(30);
    const clip = makeClip();
    transport.setAudioClips([clip]);

    transport.play();
    expect(transport.getSnapshot().playing).toBe(true);
    expect(audio.start).toHaveBeenCalledWith([clip], 0, 1, null);

    manual.step(500);
    expect(transport.getTime()).toBeCloseTo(0.5, 5);

    // Loop 0.5s -> 1.5s wraps and reschedules audio cleanly.
    transport.setLoopIn(0.5);
    transport.setLoopOut(1.5);
    expect(transport.getSnapshot().loop).toEqual({ in: 0.5, out: 1.5, enabled: true });
    manual.step(1250);
    expect(transport.getTime()).toBeCloseTo(0.75, 5);
    expect(audio.start).toHaveBeenLastCalledWith([clip], 0.75, 1, 1.5);

    // Playback rate 2x doubles progress per wall second.
    transport.setPlaybackRate(2);
    manual.step(200);
    expect(transport.getTime()).toBeCloseTo(1.15, 5);

    // Step frames pauses and steps cleanly.
    transport.stepFrames(1);
    expect(transport.getSnapshot().playing).toBe(false);
    expect(audio.stop).toHaveBeenCalled();

    // Markers deduplicate on the same frame and stay sorted.
    const m1 = transport.addMarker(2.0, 'Theorem');
    const m2 = transport.addMarker(0.5, 'Intro');
    expect(transport.addMarker(2.0)).toBe(m1);
    expect(transport.getSnapshot().markers.map((m) => m.id)).toEqual([m2.id, m1.id]);
    transport.removeMarker(m2.id);
    expect(transport.getSnapshot().markers.map((m) => m.id)).toEqual([m1.id]);

    // Stopping at end when loop is cleared.
    transport.clearLoop();
    transport.seek(3.8);
    transport.setPlaybackRate(1);
    transport.play();
    manual.step(300);
    expect(transport.getTime()).toBe(4);
    expect(transport.getSnapshot().playing).toBe(false);
    expect(times.at(-1)).toBe(4);
    transport.dispose();
    expect(audio.dispose).toHaveBeenCalled();
  });

  it('plays from the start again once the scene is over, although the timeline shows more', () => {
    const manual = createManualClock();
    const transport = new StudioTransport({ clock: manual.clock });
    transport.setDuration(4, 1);
    transport.seek(1);
    transport.play();
    expect(transport.getTime()).toBe(0);
    transport.pause();
    transport.seek(0.5);
    transport.play();
    expect(transport.getTime()).toBe(0.5);
    transport.pause();
    // A longer scene moves the point from which Play starts again.
    transport.setDuration(4, 3);
    transport.seek(1);
    transport.play();
    expect(transport.getTime()).toBe(1);
    transport.dispose();
  });

  it('stops at the end of the scene, although the timeline shows more', () => {
    const manual = createManualClock();
    const transport = new StudioTransport({ clock: manual.clock });
    transport.setDuration(4, 2.7);
    transport.seek(2.5);
    transport.play();
    for (let i = 0; i < 30 && transport.getSnapshot().playing; i++) manual.step(16);
    expect(transport.getTime()).toBe(2.7);
    expect(transport.getSnapshot().playing).toBe(false);
    // The rest of the timeline can still be looked at, and a loop without an end closes with the scene.
    transport.seek(3.5);
    expect(transport.getTime()).toBe(3.5);
    transport.setLoopIn(1);
    expect(transport.getSnapshot().loop.out).toBe(2.7);
    transport.dispose();
  });

  it('hands off a playing still to rendered media at the current time and speed without a live clock left running', () => {
    const manual = createManualClock();
    const transport = new StudioTransport({ clock: manual.clock });
    transport.setDuration(5);
    transport.setPlaybackRate(2);
    transport.seek(1.2);
    transport.play();
    manual.step(100);
    const video = createFakeMedia(true);
    transport.attachMedia(video);
    expect(transport.getSnapshot()).toMatchObject({ mode: 'media', playing: true });
    expect(video.paused).toBe(false);
    expect(video.currentTime).toBeCloseTo(1.4);
    expect(video.playbackRate).toBe(2);
    expect(manual.pendingCount()).toBe(0);
    video.fireFrame(1.65);
    expect(transport.getTime()).toBe(1.65);
    // Back to live: the same time, still playing, on the live clock.
    transport.attachMedia(null);
    expect(transport.getSnapshot()).toMatchObject({ mode: 'live', playing: true });
    expect(video.paused).toBe(true);
    manual.step(100);
    expect(transport.getTime()).toBeCloseTo(1.85);
    transport.pause();
    transport.attachMedia(createFakeMedia(true));
    transport.attachMedia(null);
    expect(transport.getSnapshot().playing).toBe(false);
    transport.dispose();
  });

  it('follows rendered video via requestVideoFrameCallback and timeupdate fallback with loop wrapping', () => {
    const transport = new StudioTransport();
    transport.setDuration(5);
    const times: number[] = [];
    transport.subscribeTime(() => times.push(transport.getTime()));

    const vfcMedia = createFakeMedia(true);
    transport.attachMedia(vfcMedia);
    expect(transport.getSnapshot().mode).toBe('media');
    transport.setLoopIn(1);
    transport.setLoopOut(2);
    transport.play();
    expect(vfcMedia.currentTime).toBe(1);
    vfcMedia.fireFrame(1.4);
    expect(transport.getTime()).toBeCloseTo(1.4, 5);
    vfcMedia.fireFrame(2.05);
    expect(vfcMedia.currentTime).toBe(1);
    expect(transport.getTime()).toBe(1);

    // Fallback path without requestVideoFrameCallback uses timeupdate.
    const fallbackMedia = createFakeMedia(false);
    transport.attachMedia(fallbackMedia);
    transport.clearLoop();
    transport.play();
    fallbackMedia.currentTime = 2.5;
    fallbackMedia.emit('timeupdate');
    expect(transport.getTime()).toBeCloseTo(2.5, 5);
    transport.pause();
    expect(fallbackMedia.paused).toBe(true);
    expect(times.length).toBeGreaterThan(0);
  });

  it('plays a video of a part inside that part and goes on by itself outside it', () => {
    const manual = createManualClock();
    const transport = new StudioTransport({ clock: manual.clock });
    transport.setDuration(20);
    transport.seek(6);
    const video = createFakeMedia(true);
    transport.attachMedia(video, { start: 5, end: 8 });
    transport.seek(6.5);
    expect(video.currentTime).toBe(1.5);
    transport.play();
    expect(video.currentTime).toBe(1.5);
    video.fireFrame(2);
    expect(transport.getTime()).toBe(7);

    // The end of the part: the timeline plays on.
    video.pause();
    video.emit('ended');
    expect(transport.getSnapshot()).toMatchObject({ mode: 'live', playing: true });
    expect(transport.getTime()).toBe(8);
    manual.step(100);
    expect(transport.getTime()).toBeCloseTo(8.1);
    transport.pause();

    // Leaving it by hand keeps the clock where it was put, whatever the video still reports.
    transport.seek(6);
    transport.attachMedia(video, { start: 5, end: 8 });
    transport.seek(12);
    expect(transport.getSnapshot().mode).toBe('live');
    video.currentTime = 3;
    video.emit('timeupdate');
    expect(transport.getTime()).toBe(12);
    transport.dispose();
  });

  it('goes round a loop that is exactly the rendered part', () => {
    const transport = new StudioTransport({ clock: createManualClock().clock });
    transport.setDuration(20);
    transport.seek(5);
    transport.setLoopIn();
    transport.seek(8);
    transport.setLoopOut();
    transport.seek(7);
    const video = createFakeMedia(true);
    transport.attachMedia(video, { start: 5, end: 8 });
    transport.play();
    video.fireFrame(2.96);
    video.pause();
    video.emit('ended');
    expect(transport.getTime()).toBe(5);
    expect(video.currentTime).toBe(0);
    expect(transport.getSnapshot()).toMatchObject({ mode: 'media', playing: true });
    transport.dispose();
  });

  it('schedules decoded clips through WebAudioClipPlayer with trim, volume and fades', async () => {
    const startMock = vi.fn();
    const stopMock = vi.fn();
    const setValueAtTime = vi.fn();
    const linearRampToValueAtTime = vi.fn();
    const fakeContext = {
      state: 'running',
      currentTime: 10,
      destination: {},
      resume: vi.fn().mockResolvedValue(undefined),
      close: vi.fn().mockResolvedValue(undefined),
      decodeAudioData: vi.fn().mockResolvedValue({ duration: 10 } as AudioBuffer),
      createBufferSource: vi.fn(() => ({
        buffer: null,
        playbackRate: { value: 1 },
        connect: vi.fn().mockReturnThis(),
        start: startMock,
        stop: stopMock,
        disconnect: vi.fn(),
        onended: null,
      })),
      createGain: vi.fn(() => ({
        gain: { setValueAtTime, linearRampToValueAtTime },
        connect: vi.fn().mockReturnThis(),
      })),
    } as unknown as AudioContext;

    const originalFetch = globalThis.fetch;
    globalThis.fetch = vi.fn().mockResolvedValue({
      ok: true,
      arrayBuffer: () => Promise.resolve(new ArrayBuffer(8)),
    } as Response);

    try {
      const player = new WebAudioClipPlayer((id) => `/api/assets/${id}`, () => fakeContext, () => 0);
      player.start([makeClip()], 0.5, 1, null);
      await new Promise((resolve) => setTimeout(resolve, 0));
      expect(startMock).toHaveBeenCalledWith(10.5, 0.5, 3);
      expect(setValueAtTime).toHaveBeenCalled();
      expect(linearRampToValueAtTime).toHaveBeenCalled();
      player.stop();
      expect(stopMock).toHaveBeenCalled();
      player.dispose();
    } finally {
      globalThis.fetch = originalFetch;
    }
  });

  it('starts a sound where the playhead is once a sleeping sound card has woken up', async () => {
    let now = 1000;
    let wake: () => void = () => {};
    const start = vi.fn();
    const card = { state: 'suspended', currentTime: 0 };
    const fakeContext = Object.assign(card, {
      destination: {},
      resume: () => new Promise<void>((resolve) => { wake = resolve; }),
      close: vi.fn().mockResolvedValue(undefined),
      decodeAudioData: vi.fn().mockResolvedValue({ duration: 10 } as AudioBuffer),
      createBufferSource: () => ({ playbackRate: { value: 1 }, connect: vi.fn().mockReturnThis(), start, stop: vi.fn(), disconnect: vi.fn() }),
      createGain: () => ({ gain: { setValueAtTime: vi.fn(), linearRampToValueAtTime: vi.fn() }, connect: vi.fn().mockReturnThis() }),
    }) as unknown as AudioContext;
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: true, arrayBuffer: () => Promise.resolve(new ArrayBuffer(8)) }));
    try {
      const player = new WebAudioClipPlayer((id) => `/api/assets/${id}`, () => { now += 100; return fakeContext; }, () => now);
      player.start([makeClip()], 2, 1, null);
      await new Promise((resolve) => setTimeout(resolve, 0));
      expect(start).not.toHaveBeenCalled();
      wake();
      await new Promise((resolve) => setTimeout(resolve, 20));
      // It says that it runs, but its clock does not yet. After one tick it pauses again.
      now += 100;
      card.currentTime = 0.01;
      await new Promise((resolve) => setTimeout(resolve, 40));
      expect(start).not.toHaveBeenCalled();
      now += 50;
      card.currentTime = 0.06;
      // The clip starts at 1 s with 0.5 s cut off, and the playhead has moved from 2 s to 2.25 s.
      await vi.waitFor(() => expect(start).toHaveBeenCalledWith(0.06, 1.75, 1.75));
      player.dispose();
    } finally {
      vi.unstubAllGlobals();
    }
  });
});
