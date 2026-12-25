import type { QueryClient } from '@tanstack/react-query';
import type { RenderJob } from '../types';

const terminal = new Set(['succeeded', 'failed', 'cancelled']);
const statuses = new Set(['queued', 'running', ...terminal]);
export const isTerminalRender = (job: RenderJob | undefined) => job !== undefined && terminal.has(job.status);

// Keep at most two HTTP/1 connections so playback, saves, and ordinary requests still have slots.
export const MAX_RENDER_STREAMS = 2;
export function renderStreamCandidates(ids: readonly string[], visibleId: string | null) {
  const sorted = [...new Set(ids)].sort();
  if (visibleId && sorted.includes(visibleId)) {
    // The job whose logs the user can see always gets a slot. Keep the others deterministic.
    return [visibleId, ...sorted.filter(id => id !== visibleId)].slice(0, MAX_RENDER_STREAMS).sort();
  }
  return sorted.slice(0, MAX_RENDER_STREAMS);
}
export const LOG_TAIL_CHARS = 32_768;
const HANDSHAKE_MS = 3500;

export interface RenderSubscription { close(): void; replayLogs(): void }

type EventHandlers = {
  current: () => boolean; status: (job: RenderJob) => void; logs: (tail: string) => void; fallback: () => void;
};
type OpenStream = (url: string) => EventSource;

export function subscribeCachedRenderEvents(client: QueryClient, cacheKey: readonly unknown[], id: string,
  handlers: Omit<EventHandlers, 'status'>, open?: OpenStream): RenderSubscription {
  // A formerly-polled overflow job can acquire a stream slot. Prevent its stale GET from
  // overwriting a newer streamed transition (or a terminal result) when it finally returns.
  void client.cancelQueries({ queryKey: cacheKey, exact: true });
  return subscribeRenderEvents(id, { ...handlers, status: job => { client.setQueryData<RenderJob>(cacheKey, job); } }, open);
}

export function subscribeRenderEvents(id: string, handlers: EventHandlers,
  open: OpenStream = url => new EventSource(url)): RenderSubscription {
  let stream: EventSource | undefined;
  let timer: ReturnType<typeof setTimeout> | undefined;
  let closed = false, authorized = false, tail: string | null = null;
  const close = () => { closed = true; clearTimeout(timer); stream?.close(); };
  const fallback = () => {
    if (closed) return;
    close();
    if (handlers.current()) handlers.fallback();
  };
  const replayLogs = () => {
    if (!closed && authorized && tail !== null && handlers.current()) handlers.logs(tail);
  };
  try {
    // A relative URL uses the normal same-origin session cookie. Never put credentials in the URL.
    stream = open('/api/renders/' + encodeURIComponent(id) + '/events');
    timer = setTimeout(fallback, HANDSHAKE_MS);
    stream.onerror = fallback; // close disables native auto-retry; ordinary polling takes over.
    stream.addEventListener('status', (event: MessageEvent<string>) => {
      if (closed || !handlers.current()) return;
      try {
        const job = JSON.parse(event.data) as RenderJob;
        if (job?.id !== id || !statuses.has(job.status) || typeof job.updatedAt !== 'string'
          || typeof job.createdAt !== 'string') throw Error('Invalid render status');
        clearTimeout(timer);
        if (!authorized) { authorized = true; replayLogs(); }
        if (isTerminalRender(job)) close();
        handlers.status(job);
      } catch { fallback(); }
    });
    stream.addEventListener('logs', (event: MessageEvent<string>) => {
      if (closed || !handlers.current()) return;
      try {
        const chunk: unknown = JSON.parse(event.data);
        if (!chunk || typeof chunk !== 'object' || !('text' in chunk) || typeof chunk.text !== 'string'
          || !('reset' in chunk) || typeof chunk.reset !== 'boolean') throw Error('Invalid render log');
        tail = ((chunk.reset ? '' : tail ?? '') + chunk.text).slice(-LOG_TAIL_CHARS);
        replayLogs();
      } catch { fallback(); }
    });
  } catch { fallback(); }
  return { close, replayLogs };
}
