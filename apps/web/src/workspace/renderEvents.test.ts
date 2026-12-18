import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { QueryClient } from '@tanstack/react-query';
import { LOG_TAIL_CHARS, renderStreamCandidates, subscribeCachedRenderEvents, subscribeRenderEvents } from './renderEvents';

function setup() {
  class Stream extends EventTarget {
    close = vi.fn(); onerror: (() => void) | null = null;
    push(type: string, event: unknown) { this.dispatchEvent(new MessageEvent(type, { data: JSON.stringify(event) })); }
  }
  const stream = new Stream(), open = vi.fn(() => stream as unknown as EventSource);
  const handlers = { status: vi.fn(), fallback: vi.fn(), logs: vi.fn(), current: vi.fn(() => true) };
  const sub = subscribeRenderEvents('job/a', handlers, open);
  const job = { id: 'job/a', status: 'running', stage: 'running', createdAt: 't0', updatedAt: 't1' };
  return { stream, sub, handlers, open, job };
}
beforeEach(() => vi.useFakeTimers());
afterEach(() => vi.useRealTimers());

describe('scoped render push with polling fallback', () => {
  it('uses only a same-origin path, applies verified job snapshots and limits/reset-appends active logs', () => {
    const { open, stream, handlers, job, sub } = setup();
    expect(open.mock.calls[0]).toEqual(['/api/renders/job%2Fa/events']);
    stream.push('logs', { text: 'old', reset: true });
    expect(handlers.logs).not.toHaveBeenCalled();
    stream.push('status', job);
    stream.push('logs', { text: ' append', reset: false });
    expect(handlers.logs.mock.calls.map(c => c[0])).toEqual(['old', 'old append']);
    stream.push('logs', { text: 'X'.repeat(LOG_TAIL_CHARS + 20), reset: true });
    expect(handlers.logs.mock.lastCall?.[0]).toHaveLength(LOG_TAIL_CHARS);
    stream.push('status', { ...job, status: 'succeeded', artifactUrl: '/artifact' });
    expect(handlers.status.mock.lastCall?.[0].artifactUrl).toBe('/artifact');
    expect(stream.close).toHaveBeenCalledTimes(1);
    stream.onerror?.(); sub.replayLogs();
    expect(handlers.fallback).not.toHaveBeenCalled();
  });
  it('closes rather than automatically reconnecting and falls back only once on interruption', () => {
    const { stream, handlers, job } = setup();
    stream.push('status', job); stream.onerror?.(); stream.onerror?.(); stream.push('status', job);
    expect(handlers.fallback).toHaveBeenCalledTimes(1);
    expect(handlers.status).toHaveBeenCalledTimes(1);
    expect(stream.close).toHaveBeenCalledTimes(1);
  });
  it('falls back if the first authorized snapshot stalls or a foreign job ID arrives', () => {
    for (const reason of ['timeout', 'wrong id']) {
      const { stream, handlers, job } = setup();
      stream.push('logs', { text: 'tail', reset: true });
      if (reason === 'timeout') vi.advanceTimersByTime(4000);
      else stream.push('status', { ...job, id: 'elsewhere' });
      expect(handlers.status).not.toHaveBeenCalled();
      expect(handlers.logs).not.toHaveBeenCalled();
      expect(handlers.fallback).toHaveBeenCalledTimes(1);
    }
  });
  it('reserves a slot for the job visible in the workspace while keeping the remainder deterministic', () => {
    expect(renderStreamCandidates(['b', 'd', 'a', 'd'], 'd')).toEqual(['a', 'd']);
    expect(renderStreamCandidates(['b', 'd', 'a'], 'a')).toEqual(['a', 'b']);
    expect(renderStreamCandidates(['b', 'd', 'a'], 'removed')).toEqual(['a', 'b']);
  });
  it('does not let a late polled GET resurrect a job after promotion to a stream', async () => {
    const client = new QueryClient(), key = ['render', 'job/a', 'owner-a'];
    let resolve!: (value: unknown) => void;
    let requestSignal!: AbortSignal;
    const late = client.fetchQuery({ queryKey: key, queryFn: ({ signal }) => {
      requestSignal = signal;
      return new Promise(done => { resolve = done; });
    } }).catch(() => undefined);
    const { stream, sub, handlers, open, job } = setup();
    sub.close();
    const cached = subscribeCachedRenderEvents(client, key, job.id, handlers, open);
    expect(requestSignal.aborted).toBe(true);
    stream.push('status', { ...job, status: 'succeeded' });
    resolve({ ...job, status: 'queued' });
    await late;
    expect(client.getQueryData(key)).toEqual({ ...job, status: 'succeeded' });
    cached.close(); client.clear();
  });
  it('never delivers results after account change or unmount', () => {
    const { stream, sub, handlers, job } = setup();
    handlers.current.mockReturnValue(false);
    stream.push('status', job); stream.push('logs', { text: 'no', reset: true }); stream.onerror?.();
    sub.close(); handlers.current.mockReturnValue(true);
    stream.push('status', job);
    expect(handlers.status).not.toHaveBeenCalled();
    expect(handlers.logs).not.toHaveBeenCalled();
    expect(handlers.fallback).not.toHaveBeenCalled();
  });
});
