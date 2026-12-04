import { expect, type APIRequestContext, type Page } from '@playwright/test';
import { createHash } from 'node:crypto';
import { readFileSync } from 'node:fs';

/*
 * Shared configuration for hosted release specs.
 *
 * MANIM_STUDIO_E2E_HOSTED_URL       exact public origin, for example https://studio.internal.example
 * MANIM_STUDIO_E2E_HOSTED_ACCOUNTS  path to an operator-owned JSON file outside the repository:
 *                                   {"accounts": {"a": {"username", "password"}, "b": {"username", "password"}}}
 * MANIM_STUDIO_E2E_REQUIRE_HOSTED   "1" in release checks: missing configuration fails instead of skipping
 *
 * Credentials and session tokens are never printed, attached or written to test output.
 */

export type Account = { username: string; password: string };

export const COOKIE = '__Host-manim-studio';
export const origin = process.env.MANIM_STUDIO_E2E_HOSTED_URL;
export const accountsFile = process.env.MANIM_STUDIO_E2E_HOSTED_ACCOUNTS;
export const required = process.env.MANIM_STUDIO_E2E_REQUIRE_HOSTED === '1';

export const sha256 = (bytes: Buffer) => createHash('sha256').update(bytes).digest('hex');

export function hostedAccounts(extra: Record<string, string | undefined> = {}): { a: Account; b: Account } {
  const missing = Object.entries({
    MANIM_STUDIO_E2E_HOSTED_URL: origin, MANIM_STUDIO_E2E_HOSTED_ACCOUNTS: accountsFile, ...extra,
  }).filter(([, value]) => !value).map(([name]) => name);
  if (missing.length) throw new Error(`Hosted release configuration is missing: ${missing.join(', ')}`);
  const parsed = new URL(origin!);
  if (parsed.protocol !== 'https:' || parsed.origin !== origin) throw new Error('MANIM_STUDIO_E2E_HOSTED_URL must be an exact HTTPS origin.');
  // Files saved by Windows tools may start with a byte order mark.
  const { accounts } = JSON.parse(readFileSync(accountsFile!, 'utf8').replace(/^﻿/, '')) as { accounts: Record<string, Account> };
  const a = accounts?.a;
  const b = accounts?.b;
  if (!a?.username || !a?.password || !b?.username || !b?.password) throw new Error('The accounts file needs accounts a and b.');
  if (a.username === b.username || a.password === b.password) throw new Error('Accounts a and b need separate usernames and passwords.');
  return { a, b };
}

/** Sign-in, redeem and signup share per-client limits at nginx and in the API, and one test runner is one client.
 *  Wait out a 429 using its Retry-After rather than raise the limits under test, then return the real answer. */
export async function waitOut429<T extends { status(): number; headers(): Record<string, string> }>(
  send: () => Promise<T>): Promise<T> {
  for (let attempt = 0; ; attempt += 1) {
    const response = await send();
    if (response.status() !== 429 || attempt === 5) return response;
    const seconds = Number(response.headers()['retry-after'] ?? '30');
    await new Promise((resolve) => setTimeout(resolve, seconds * 1000 + 500));
  }
}

export async function csrfHeaders(request: APIRequestContext) {
  const session = await (await request.get('/api/session')).json();
  expect(session.csrfToken, 'signed-in session exposes a CSRF token').toMatch(/^[0-9a-f]{64}$/);
  return { Origin: origin!, 'X-CSRF-Token': session.csrfToken as string };
}

export async function signIn(page: Page, account: Account) {
  await page.goto('/');
  for (let attempt = 0; ; attempt += 1) {
    await page.getByLabel('Username').fill(account.username);
    await page.getByLabel('Password').fill(account.password);
    const login = page.waitForResponse((response) => response.url().endsWith('/api/session/login'), { timeout: 60_000 });
    await page.getByRole('button', { name: 'Sign in', exact: true }).click();
    const response = await login;
    if (response.status() === 429 && attempt < 3) {
      // One test runner is one client for the login limit; wait it out rather than raise the limit.
      await page.waitForTimeout(Number(response.headers()['retry-after'] ?? '30') * 1000 + 500);
      continue;
    }
    expect(response.status()).toBe(200);
    break;
  }
  await expect(page.getByRole('button', { name: 'Sign out' })).toBeVisible({ timeout: 60_000 });
  const cookie = (await page.context().cookies()).find((item) => item.name === COOKIE);
  expect(cookie, 'session cookie is set').toBeDefined();
  expect(cookie!.secure && cookie!.httpOnly && cookie!.sameSite === 'Strict' && cookie!.path === '/').toBe(true);
}
