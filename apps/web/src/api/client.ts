import type { BrowserSession, ValidationIssue } from '../types';

export type { BrowserSession };

let browserSession: BrowserSession | null = null;

export function setBrowserSession(session: BrowserSession | null) {
  browserSession = session;
}

export function browserAccountId() {
  return browserSession?.account?.id ?? null;
}

/** Whether this editor works against a hosted server, and as which signed-in account. */
export function browserWorkspace() {
  return { hosted: Boolean(browserSession?.hosted), username: browserSession?.account?.username ?? null };
}

export class ApiError extends Error {
  readonly issues: ValidationIssue[];
  readonly status?: number;

  constructor(message: string, issues: ValidationIssue[], status?: number) {
    super(message);
    this.name = 'ApiError';
    this.issues = issues;
    this.status = status;
  }
}

function structuredIssues(detail: unknown): ValidationIssue[] {
  if (!Array.isArray(detail)) return [];
  return detail.filter((entry): entry is ValidationIssue => Boolean(
    entry && typeof entry === 'object'
    && typeof (entry as { code?: unknown }).code === 'string'
    && typeof (entry as { message?: unknown }).message === 'string',
  ));
}

const NO_ANSWER = 'The studio server does not answer. Check that it is running, then try again.';

export async function fetchApi(path: string, init?: RequestInit) {
  const headers = new Headers(init?.headers);
  if (init?.body instanceof FormData) headers.delete('Content-Type');
  else if (!headers.has('Content-Type')) headers.set('Content-Type', 'application/json');
  if (browserSession?.csrfToken && init?.method && !['GET', 'HEAD'].includes(init.method)) {
    headers.set('X-CSRF-Token', browserSession.csrfToken);
  }
  try {
    return await fetch(path, { ...init, headers, credentials: 'same-origin' });
  } catch (error) {
    // The browser's own words for this are "Failed to fetch". It stays a TypeError: that is how callers know it.
    throw error instanceof TypeError ? new TypeError(NO_ANSWER, { cause: error }) : error;
  }
}

export async function parseApiError(response: Response): Promise<ApiError> {
  const text = await response.text().catch(() => '');
  // A web server in front of the studio answers with an empty 5xx when the studio itself is not running.
  if (!text && response.status >= 500) return new ApiError(NO_ANSWER, [], response.status);
  let body: { detail?: unknown } | null = null;
  try { body = JSON.parse(text) as { detail?: unknown } | null; } catch { /* Not JSON: the status has to do. */ }
  const detail = Array.isArray(body?.detail)
    ? [...new Set(body.detail.map((entry) => (entry as { message?: string; msg?: string }).message ?? (entry as { msg?: string }).msg ?? String(entry)))].join('\n')
    : typeof body?.detail === 'string' && body.detail
      ? body.detail
      : `${response.status}${response.statusText ? ` ${response.statusText}` : ''}`;
  return new ApiError(detail, structuredIssues(body?.detail), response.status);
}

export async function fetchChecked(path: string, init?: RequestInit): Promise<Response> {
  const response = await fetchApi(path, init);
  if (response.status === 401 && browserSession?.account && !path.startsWith('/api/session')) {
    window.location.reload();
  }
  if (!response.ok) {
    throw await parseApiError(response);
  }
  return response;
}

export async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetchChecked(path, init);
  if (response.status === 204) return undefined as T;
  return response.json() as Promise<T>;
}
