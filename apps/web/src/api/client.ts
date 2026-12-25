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

export function fetchApi(path: string, init?: RequestInit) {
  const headers = new Headers(init?.headers);
  if (init?.body instanceof FormData) headers.delete('Content-Type');
  else if (!headers.has('Content-Type')) headers.set('Content-Type', 'application/json');
  if (browserSession?.csrfToken && init?.method && !['GET', 'HEAD'].includes(init.method)) {
    headers.set('X-CSRF-Token', browserSession.csrfToken);
  }
  return fetch(path, { ...init, headers, credentials: 'same-origin' });
}

export async function parseApiError(response: Response): Promise<ApiError> {
  const body = await response.json().catch(() => null) as { detail?: unknown } | null;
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
