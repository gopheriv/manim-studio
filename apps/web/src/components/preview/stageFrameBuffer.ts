import { ApiError } from '../../api/client';
import type { EvaluatedScene, ProjectGraph, SceneConfig, TimelineEvent } from '../../types';

export type StageRequest = {
  scope: string; graph: ProjectGraph; timeline: TimelineEvent[]; scene: SceneConfig;
  time: number; duration: number; playing: boolean;
  /** Names what the graph differs in from the saved scene while a value is held or dragged. Only used when paused. */
  variant?: string;
  /** Names exactly what was evaluated, so the frame can stay when a dragged value is saved. */
  content?: string;
};
export type StageFrame = { scope: string; key: string; content?: string; state: EvaluatedScene };
export type StageFailure = { scope: string; key: string; error: string };

type API = {
  evaluate: (g: ProjectGraph, t: TimelineEvent[], s: SceneConfig, time: number, signal: AbortSignal) => Promise<EvaluatedScene>;
  evaluateBatch: (g: ProjectGraph, t: TimelineEvent[], s: SceneConfig, times: number[], signal: AbortSignal) => Promise<{ frames: EvaluatedScene[] }>;
  evaluateKnown?: (digest: string, times: number[], signal: AbortSignal) => Promise<{ frames: EvaluatedScene[] }>;
};
/** After this many answers of "send the scene again" in a row the server does not keep scenes, or not between requests. */
const MISSES = 3;
const BATCH = 8, KEEP = BATCH * 2, LEAD = 2;
const rate = (s: SceneConfig) => Math.max(1, Math.min(60, s.frameRate || 30));
const indexAt = (t: number, s: SceneConfig) => Math.floor(t * rate(s) + 1e-6);
const gridTime = (i: number, s: SceneConfig) => Number((i / rate(s)).toFixed(6));
export const stageKey = (t: number, playing: boolean, s: SceneConfig, variant = '') =>
  playing ? 'frame:' + indexAt(t, s) : 'time:' + t + (variant && '|' + variant);

/** One bounded, component-local frame window. Only the current request can choose what is drawn. */
export class StageFrameBuffer {
  private latest: StageRequest | null = null;
  private cached = new Map<number, EvaluatedScene>();
  private pending: AbortController | null = null;
  private timer: ReturnType<typeof setTimeout> | null = null;
  private shown: string | null = null;
  private pausedKey: string | null = null;
  private singleOnly = false;
  private retryAfter = 0;
  /** What the server evaluated last and the name it gave that scene. */
  private known: { content: string; digest: string } | null = null;
  private misses = 0;
  private disposed = false;

  constructor(private api: API, private show: (frame: StageFrame) => void, private fail: (error: StageFailure) => void) {}

  private cancel() {
    this.pending?.abort();
    this.pending = null;
    if (this.timer !== null) clearTimeout(this.timer);
    this.timer = null;
  }
  dispose() {
    this.disposed = true;
    this.cancel();
    this.cached.clear();
    this.latest = null;
  }
  update(r: StageRequest) {
    if (this.disposed) return;
    const prev = this.latest;
    const scopeChange = prev?.scope !== r.scope;
    const modeChange = prev?.playing !== r.playing;
    const seek = prev && (r.time < prev.time || r.time - prev.time > 0.5);
    // Taking hold of a value and letting go are changes of their own; between them, only the value moves.
    const holdChange = Boolean(prev?.variant) !== Boolean(r.variant);
    if (scopeChange || modeChange || seek || holdChange || (!r.playing && prev?.time !== r.time)) {
      this.cancel();
      this.pausedKey = null;
      this.retryAfter = 0;
      if (scopeChange || seek) {
        this.cached.clear(); // A late old request must never draw after a scene switch, loop or seek.
        this.shown = null;
      }
      if (scopeChange) this.singleOnly = false;
    }
    this.latest = r;
    if (r.playing) this.play();
    else {
      const key = stageKey(r.time, false, r.scene, r.variant);
      if (r.variant) { this.follow(); return; }
      if (key === this.pausedKey || this.timer !== null) return;
      this.timer = setTimeout(() => {
        this.timer = null;
        this.pausedKey = key;
        void this.fetch(r, [], true);
      }, 90);
    }
  }
  /** While a value is dragged: one request at a time, and the next one starts at once with the newest value. */
  private follow() {
    const r = this.latest;
    if (!r?.variant || r.playing || this.pending) return;
    const key = stageKey(r.time, false, r.scene, r.variant);
    if (key === this.pausedKey) return;
    this.pausedKey = key;
    void this.fetch(r, [], true);
  }
  private publish(r: StageRequest, key: string, state: EvaluatedScene) {
    if (this.shown === key) return;
    this.shown = key;
    this.show({ scope: r.scope, key, state, ...(r.content === undefined ? {} : { content: r.content }) });
  }
  private play() {
    const r = this.latest;
    if (!r?.playing) return;
    const idx = indexAt(r.time, r.scene);
    const hit = this.cached.get(idx);
    if (hit) this.publish(r, stageKey(r.time, true, r.scene), hit);
    if (this.pending || Date.now() < this.retryAfter) return;
    const last = Math.max(idx, indexAt(Math.min(r.duration, 3600), r.scene));
    let start = idx;
    while (start <= last && this.cached.has(start)) start++;
    if (start > last || start > idx + (this.singleOnly ? 0 : LEAD)) return;
    const n = Math.min(this.singleOnly ? 1 : BATCH, last - start + 1);
    void this.fetch(r, Array.from({ length: n }, (_, k) => start + k), false);
  }
  /** The scene itself is only sent when the server does not have it: after an edit, or when it has let go of it. */
  private async evaluate(r: StageRequest, times: number[], single: boolean, signal: AbortSignal): Promise<EvaluatedScene[]> {
    const content = r.content ?? r.scope;
    if (this.api.evaluateKnown && this.known?.content === content && this.misses < MISSES) {
      try {
        const { frames } = await this.api.evaluateKnown(this.known.digest, times, signal);
        this.misses = 0;
        return frames;
      } catch (err) {
        if (signal.aborted || !(err instanceof ApiError) || ![404, 405].includes(err.status ?? 0)) throw err;
        this.known = null;
        this.misses += 1;
      }
    }
    const frames = single
      ? [await this.api.evaluate(r.graph, r.timeline, r.scene, times[0], signal)]
      : (await this.api.evaluateBatch(r.graph, r.timeline, r.scene, times, signal)).frames;
    const digest = Array.isArray(frames) ? frames[0]?.irDigest : undefined;
    if (digest) this.known = { content, digest };
    return frames;
  }
  private async fetch(r: StageRequest, indices: number[], paused: boolean) {
    const ctrl = new AbortController();
    this.pending = ctrl;
    const single = paused || this.singleOnly;
    const times = paused ? [r.time] : indices.map(i => gridTime(i, r.scene));
    try {
      const frames = await this.evaluate(r, times, single, ctrl.signal);
      if (ctrl.signal.aborted || this.disposed || this.pending !== ctrl) return;
      if (!Array.isArray(frames) || frames.length !== times.length || frames.some(f => !f || !Number.isFinite(f.time))) {
        throw Error('The preview server returned an incomplete frame window.');
      }
      if (paused) this.publish(r, stageKey(r.time, false, r.scene, r.variant), frames[0]);
      else {
        indices.forEach((i, k) => this.cached.set(i, frames[k]));
        while (this.cached.size > KEEP) this.cached.delete(this.cached.keys().next().value!);
        // When one round trip is slower than the entire window, retain an actual prior frame rather
        // than hiding output indefinitely. Never paint a future frame or one from a superseded seek.
        const latest = this.latest!;
        const idx = indexAt(latest.time, latest.scene);
        const usable = indices.filter(i => i <= idx).at(-1);
        if (usable !== undefined) this.publish(latest, 'frame:' + usable, this.cached.get(usable)!);
      }
    } catch (err) {
      if (ctrl.signal.aborted || this.disposed || this.pending !== ctrl) return;
      if (!single && err instanceof ApiError && [404, 405, 413].includes(err.status ?? 0)) {
        // Explicit compatibility path: older servers without batching / payload too large. Never
        // step around authorization, validation, cancellation, or unsupported-object diagnostics.
        this.singleOnly = true;
      } else {
        const latest = this.latest!;
        this.fail({ scope: r.scope, key: stageKey(latest.time, latest.playing, latest.scene, latest.variant),
          error: err instanceof Error ? err.message : 'Could not evaluate this scene.' });
        this.retryAfter = Date.now() + 500;
      }
    } finally {
      if (this.pending === ctrl) {
        this.pending = null;
        if (!this.disposed) { this.play(); this.follow(); }
      }
    }
  }
}
