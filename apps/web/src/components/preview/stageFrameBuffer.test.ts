import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { ApiError } from '../../api/client';
import type { EvaluatedScene } from '../../types';
import { StageFrameBuffer, type StageRequest } from './stageFrameBuffer';

const frame = (time: number): EvaluatedScene => ({ mode: 'approximate', supported: true, time, duration: 10,
  irDigest: 'id', frameWidth: 14, frameHeight: 8, background: '#000000', objects: [], warnings: [] });
const base: StageRequest = { scope: 'ownerA/scene1/revision1', graph: { schemaVersion: '1.0.0', nodes: [], edges: [] },
  timeline: [], scene: { background: '#000000', quality: 'preview', frameRate: 30, frameWidth: 14, frameHeight: 8 },
  time: 0, duration: 10, playing: true };
function setup() {
  const batch = vi.fn(async (_g: unknown, _t: unknown, _s: unknown, times: number[], _signal: AbortSignal) => ({ frames: times.map(frame) }));
  const single = vi.fn(async (_g: unknown, _t: unknown, _s: unknown, time: number, _signal: AbortSignal) => frame(time));
  const show = vi.fn(), fail = vi.fn(), buffer = new StageFrameBuffer({ evaluate: single, evaluateBatch: batch }, show, fail);
  return { batch, single, show, fail, buffer };
}
async function flush() { await vi.advanceTimersByTimeAsync(0); }
beforeEach(() => vi.useFakeTimers());
afterEach(() => vi.useRealTimers());

describe('the fast geometry frame window', () => {
  it('keeps reads on the frame grid, prefetches ahead without painting a future time, and holds one in flight', async () => {
    const { buffer, batch, show } = setup();
    buffer.update(base);
    expect(batch.mock.calls[0][3]).toHaveLength(8);
    buffer.update({ ...base, time: 0.04 });
    expect(batch).toHaveBeenCalledTimes(1);
    await flush();
    expect(show.mock.lastCall?.[0].state.time).toBeCloseTo(1 / 30);
    buffer.update({ ...base, time: 0.21 });
    await flush();
    expect(batch).toHaveBeenCalledTimes(2);
    expect(batch.mock.calls[1][3][0]).toBeCloseTo(8 / 30);
    expect(show.mock.lastCall?.[0].state.time).toBeCloseTo(6 / 30);
    buffer.update({ ...base, time: 0.279 });
    expect(show.mock.lastCall?.[0].state.time).toBeCloseTo(8 / 30);
    buffer.dispose();
  });
  it('cancels a pending batch on paused seek, evaluates exact subframe offsets and ignores late responses', async () => {
    const { buffer, batch, single, show } = setup();
    let complete!: (r: { frames: EvaluatedScene[] }) => void;
    batch.mockImplementationOnce(() => new Promise(resolve => { complete = resolve; }));
    buffer.update(base);
    buffer.update({ ...base, playing: false, time: 0.21754 });
    expect(batch.mock.calls[0][4].aborted).toBe(true);
    await vi.advanceTimersByTimeAsync(75);
    buffer.update({ ...base, playing: false, time: 0.42973 });
    await vi.advanceTimersByTimeAsync(91);
    expect(single.mock.calls.map(c => c[3])).toEqual([0.42973]);
    complete({ frames: Array.from({ length: 8 }, () => frame(0.01)) });
    await flush();
    expect(show.mock.calls.map(c => c[0].state.time)).toEqual([0.42973]);
    buffer.dispose();
  });
  it('sends the scene once and then only its digest, until the server has let go of it', async () => {
    const { single, batch, show, fail } = setup();
    const known = vi.fn(async (_digest: string, times: number[], _signal: AbortSignal) => ({ frames: times.map(frame) }));
    const buffer = new StageFrameBuffer({ evaluate: single, evaluateBatch: batch, evaluateKnown: known }, show, fail);
    const seek = async (time: number, content = 'one') => {
      buffer.update({ ...base, playing: false, time, content });
      await vi.advanceTimersByTimeAsync(91);
    };
    await seek(1); await seek(2); await seek(3);
    expect(single).toHaveBeenCalledTimes(1);
    expect(known.mock.calls.map(([digest, times]) => [digest, times])).toEqual([['id', [2]], ['id', [3]]]);
    // An edit is a new scene.
    await seek(3.5, 'two');
    expect(single).toHaveBeenCalledTimes(2);
    known.mockRejectedValueOnce(new ApiError('unknown', [], 404));
    await seek(4, 'two');
    expect(single).toHaveBeenCalledTimes(3);
    expect(show.mock.lastCall?.[0].state.time).toBe(4);
    // A server that never knows the scene is not asked again and again.
    known.mockRejectedValue(new ApiError('unknown', [], 404));
    for (const time of [5, 6, 7, 8, 9]) await seek(time, 'two');
    expect(known).toHaveBeenCalledTimes(5);
    expect(fail).not.toHaveBeenCalled();
    buffer.dispose();
  });
  it('does not borrow frames from a different account/revision or a loop-back seek', async () => {
    const { buffer, batch, show } = setup();
    buffer.update({ ...base, time: 1 }); await flush();
    buffer.update({ ...base, time: 1.03, scope: 'ownerB/other/revision2' }); await flush();
    expect(batch).toHaveBeenCalledTimes(2);
    expect(show.mock.lastCall?.[0].scope).toBe('ownerB/other/revision2');
    buffer.update({ ...base, time: 0.2, scope: 'ownerB/other/revision2' }); await flush();
    expect(batch).toHaveBeenCalledTimes(3);
    expect(show.mock.lastCall?.[0].state.time).toBeCloseTo(0.2);
    buffer.dispose();
  });
  it('uses the single endpoint only for unavailable batching or oversized batches, not authorization failures', async () => {
    for (const status of [404, 405, 413, 403]) {
      const { buffer, batch, single, fail } = setup();
      batch.mockRejectedValueOnce(new ApiError('test error', [], status));
      buffer.update(base); await flush();
      expect(single).toHaveBeenCalledTimes(status === 403 ? 0 : 1);
      expect(fail).toHaveBeenCalledTimes(status === 403 ? 1 : 0);
      buffer.dispose();
    }
  });
  it('follows a held value with one request at a time, ends on the newest one, and lets go of it on release', async () => {
    const { buffer, single, show } = setup();
    const paused = { ...base, playing: false, time: 1 };
    const waiting: Array<(state: EvaluatedScene) => void> = [];
    buffer.update(paused);
    await vi.advanceTimersByTimeAsync(91);
    expect(show).toHaveBeenCalledTimes(1);
    single.mockImplementation(() => new Promise(resolve => { waiting.push(resolve); }));
    for (const variant of ['t=1', 't=1.1', 't=1.2']) buffer.update({ ...paused, variant });
    expect(single).toHaveBeenCalledTimes(2);
    waiting[0](frame(1)); await flush();
    expect(show.mock.lastCall?.[0].key).toBe('time:1|t=1');
    expect(single).toHaveBeenCalledTimes(3);
    // Released while the newest held frame is still on its way: that frame must not replace the scene again.
    buffer.update(paused);
    expect(single.mock.calls[2][4].aborted).toBe(true);
    waiting[1](frame(1)); await flush();
    expect(show).toHaveBeenCalledTimes(2);
    await vi.advanceTimersByTimeAsync(91);
    waiting[2](frame(1)); await flush();
    expect(show.mock.lastCall?.[0].key).toBe('time:1');
    buffer.dispose();
  });
  it('rejects incomplete batches, clamps the lookahead to the scene, and ignores responses after disposal', async () => {
    const { buffer, batch, fail, show } = setup();
    batch.mockResolvedValueOnce({ frames: [] });
    buffer.update({ ...base, time: 9.966, duration: 10 });
    expect(batch.mock.calls[0][3].at(-1)).toBe(10);
    await flush();
    expect(fail).toHaveBeenCalledTimes(1);
    buffer.update({ ...base, scope: 'other' });
    buffer.dispose(); await flush();
    expect(show).not.toHaveBeenCalled();
  });
});
