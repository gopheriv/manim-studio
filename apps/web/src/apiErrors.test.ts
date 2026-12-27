import { afterEach, describe, expect, it, vi } from 'vitest';
import { parseApiError, request } from './api/client';

afterEach(() => { vi.unstubAllGlobals(); });

describe('errors from the studio server', () => {
  it('says in plain words that the server does not answer', async () => {
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('Failed to fetch')));
    const error = await request('/api/projects').catch((reason: unknown) => reason);
    expect(error).toBeInstanceOf(TypeError);
    expect((error as Error).message).toContain('The studio server does not answer');
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(null, { status: 502 })));
    await expect(request('/api/projects')).rejects.toMatchObject({ status: 502, message: expect.stringContaining('does not answer') as string });
  });

  it('keeps a cancelled request apart from a server that is away', async () => {
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new DOMException('Stopped', 'AbortError')));
    await expect(request('/api/projects')).rejects.toMatchObject({ name: 'AbortError' });
  });

  it('keeps what the server says about an error', async () => {
    expect((await parseApiError(new Response('{"detail":"Not found"}', { status: 404 }))).message).toBe('Not found');
    expect((await parseApiError(new Response('Internal Server Error', { status: 500, statusText: 'Internal Server Error' }))).message).toBe('500 Internal Server Error');
  });
});
