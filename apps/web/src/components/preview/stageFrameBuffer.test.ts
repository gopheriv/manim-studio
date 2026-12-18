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
