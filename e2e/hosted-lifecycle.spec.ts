import { expect, test, type Browser, type BrowserContext, type Page, type TestInfo } from '@playwright/test';
import { execFileSync } from 'node:child_process';
import { randomBytes, randomUUID } from 'node:crypto';
import { accountsFile, csrfHeaders, hostedAccounts, origin, required, signIn, waitOut429 } from './hosted-helpers';

/*
 * The account lifecycle on a hosted deployment: operator invite, password reset, password change, sign out
 * everywhere, data export and account deletion. Every check uses one synthetic account created for the run.
 *
 * MANIM_STUDIO_E2E_OPERATOR  command prefix that reaches the API container, for example
 *                            "docker exec -i m2m-relcheck-api-1"; the spec appends `python -m app.manage_accounts ...`.
 *
 * Link tokens and passwords are credentials. They are generated per run and never logged, attached or put in
 * failure messages.
 */

const operator = process.env.MANIM_STUDIO_E2E_OPERATOR;
const LINK = /https:\/\/\S+#(invite|reset)=([A-Za-z0-9_-]{43})/;

test.skip(!(origin && accountsFile && operator) && !required,
  'Requires a hosted deployment, its accounts file and MANIM_STUDIO_E2E_OPERATOR for the operator CLI.');
test.describe.configure({ mode: 'serial' });

let username: string;
let password: string;
let projectId: string;
const contexts: BrowserContext[] = [];

function manage(action: string, account: string): string {
  const [command, ...prefix] = operator!.split(' ').filter(Boolean);
  return execFileSync(command, [...prefix, 'python', '-m', 'app.manage_accounts', action, account],
    { encoding: 'utf8', timeout: 60_000, stdio: ['ignore', 'pipe', 'pipe'] });
}

/** Issue an invite or reset link with the operator CLI. The output is never echoed: it holds the token. */
function issueLink(action: 'invite' | 'reset', account: string) {
  const match = manage(action, account).match(LINK);
  if (!match || match[1] !== action) throw new Error(`manage_accounts ${action} did not print a ${action} link`);
  return { url: match[0], token: match[2] };
}

async function openLink(page: Page, url: string) {
  try {
    await page.goto(url);
  } catch (error) {
    throw new Error(`Opening the account link failed: ${String(error).replace(/#(invite|reset)=[\w-]+/g, '#$1=[redacted]')}`);
  }
}

const newPassword = () => `pw-${randomBytes(18).toString('base64url')}`;

async function newPage(browser: Browser, info: TestInfo) {
  const context = await browser.newContext({ baseURL: origin, ignoreHTTPSErrors: info.project.use.ignoreHTTPSErrors });
  contexts.push(context);
  return context.newPage();
}

async function signedIn(browser: Browser, info: TestInfo) {
  const page = await newPage(browser, info);
  await signIn(page, { username, password });
  return page;
}

async function openAccount(page: Page) {
  await page.getByRole('button', { name: 'Account', exact: true }).click();
  const dialog = page.getByRole('dialog');
  await expect(dialog.getByRole('heading', { name: username })).toBeVisible();
  return dialog;
}

async function setPassword(page: Page, value: string, button: string) {
  await waitOut429(async () => {
    await page.locator('input[name="password"]').fill(value);
    await page.locator('input[name="repeatPassword"]').fill(value);
    const redeemed = page.waitForResponse((response) => response.url().endsWith('/api/session/redeem'));
    await page.getByRole('button', { name: button }).click();
    return redeemed;
  });
  await expect(page.getByRole('button', { name: 'Sign out' })).toBeVisible({ timeout: 60_000 });
}

async function loginStatus(page: Page, secret: string) {
  return (await waitOut429(() => page.request.post('/api/session/login', { headers: { Origin: origin! },
    data: { username, password: secret } }))).status();
}

async function redeemAgain(page: Page, token: string) {
  return (await waitOut429(() => page.request.post('/api/session/redeem', { headers: { Origin: origin! },
    data: { token, password: newPassword() } }))).status();
}

test.beforeAll(() => {
  hostedAccounts({ MANIM_STUDIO_E2E_OPERATOR: operator });
  username = `lifecycle-${randomUUID().slice(0, 8)}`;
});

test.afterAll(async () => {
  await Promise.all(contexts.map((context) => context.close()));
});

test('an operator invite enrolls a new account through a single-use link', async ({ browser }, info) => {
  const invite = issueLink('invite', username);
  const page = await newPage(browser, info);
  await openLink(page, invite.url);
  await expect(page.getByRole('heading', { name: 'Welcome to Manim Studio' })).toBeVisible();
  password = newPassword();
  await setPassword(page, password, 'Create my account');
  expect(page.url(), 'the token leaves the address bar').not.toContain(invite.token);
  expect(await redeemAgain(page, invite.token), 'an invite link works once').toBe(400);
  const editor = await signedIn(browser, info);
  // The editor says whose hosted workspace this is, and offers no control the hosted API refuses.
  await expect(editor.locator('.app-footer')).toContainText(`HOSTED WORKSPACE · ${username}`);
  await editor.locator('.dock-tab', { hasText: 'AI Search' }).click();
  await expect(editor.getByRole('button', { name: /Refresh Manim docs|Build search index/ })).toHaveCount(0);
});

test('a reset link sets a new password and signs out every session', async ({ browser }, info) => {
  const earlier = await signedIn(browser, info);
  const reset = issueLink('reset', username);
  const page = await newPage(browser, info);
  await openLink(page, reset.url);
  await expect(page.getByRole('heading', { name: 'Choose a new password' })).toBeVisible();
  const previous = password;
  password = newPassword();
  await setPassword(page, password, 'Set new password');
  expect((await earlier.request.get('/api/projects')).status(), 'the reset signs out other sessions').toBe(401);
  expect(await loginStatus(page, previous), 'the old password no longer works').toBe(401);
  expect(await redeemAgain(page, reset.token), 'a reset link works once').toBe(400);

  // A refused sign-in keeps the username and asks only for the password again.
  const form = await newPage(browser, info);
  await form.goto('/');
  await form.getByLabel('Username').fill(username);
  await form.getByLabel('Password').fill(previous);
  await form.getByRole('button', { name: 'Sign in', exact: true }).click();
  await expect(form.getByRole('alert')).toBeVisible();
  await expect(form.getByLabel('Username')).toHaveValue(username);
  await expect(form.getByLabel('Password')).toHaveValue('');
  await expect(form.getByLabel('Password')).toBeFocused();
});

test('changing the password keeps this session and signs out the other browsers', async ({ browser }, info) => {
  const [page, other] = [await signedIn(browser, info), await signedIn(browser, info)];
  const headers = await csrfHeaders(page.request);
  const refused = await page.request.post('/api/account/password', { headers,
    data: { currentPassword: `${password}-wrong`, newPassword: newPassword() } });
  expect(refused.status(), 'a wrong current password is refused').toBe(403);
  // The dialog takes focus, Escape closes it and focus returns to the Account button.
  await openAccount(page);
  await expect(page.getByLabel('Current password')).toBeFocused();
  await page.keyboard.press('Escape');
  await expect(page.getByRole('dialog')).toHaveCount(0);
  await expect(page.getByRole('button', { name: 'Account', exact: true })).toBeFocused();
  const dialog = await openAccount(page);
  const next = newPassword();
  await dialog.getByLabel('Current password').fill(password);
  await dialog.locator('input[name="newPassword"]').fill(next);
  await dialog.locator('input[name="repeatPassword"]').fill(next);
  const changed = page.waitForResponse((response) => response.url().endsWith('/api/account/password'));
  await dialog.getByRole('button', { name: 'Change password' }).click();
  expect((await changed).status()).toBe(204);
  password = next;
  expect((await page.request.get('/api/projects')).status(), 'this session stays signed in').toBe(200);
  expect((await other.request.get('/api/projects')).status(), 'other sessions are signed out').toBe(401);
});

test('sign out everywhere ends every session of the account', async ({ browser }, info) => {
  const [page, other] = [await signedIn(browser, info), await signedIn(browser, info)];
  const dialog = await openAccount(page);
  // The editor asks for confirmation; Playwright would otherwise dismiss the browser dialog.
  page.once('dialog', (confirmation) => void confirmation.accept());
  await dialog.getByRole('button', { name: 'Sign out everywhere' }).click();
  await expect(page.getByRole('heading', { name: 'Sign in to Manim Studio' })).toBeVisible({ timeout: 30_000 });
  expect((await other.request.get('/api/projects')).status()).toBe(401);
  expect((await page.request.get('/api/projects')).status()).toBe(401);
});

test('Download my data exports the account\'s own work and nothing else', async ({ browser }, info) => {
  const page = await signedIn(browser, info);
  const headers = await csrfHeaders(page.request);
  const example = (await (await page.request.get('/api/examples')).json())[0];
  const created = await page.request.post('/api/projects', { headers,
    data: { ...example, id: randomUUID(), name: `Lifecycle export ${username}` } });
  expect(created.status()).toBe(201);
  projectId = (await created.json()).id;
  const others = new Set<string>();
  const accounts = hostedAccounts();
  const otherPage = await newPage(browser, info);
  await signIn(otherPage, accounts.a);
  for (const item of await (await otherPage.request.get('/api/projects')).json()) others.add(item.id);

  const dialog = await openAccount(page);
  const [download] = await Promise.all([page.waitForEvent('download'), dialog.getByRole('link', { name: 'Download my data' }).click()]);
  const file = info.outputPath('export.zip');
  await download.saveAs(file);
  const python = process.platform === 'win32' ? 'python' : 'python3';
  const listing = JSON.parse(execFileSync(python, ['-c', [
    'import json, sys, zipfile',
    'z = zipfile.ZipFile(sys.argv[1])',
    'other = sys.argv[2].encode()',
    'leaks = [n for n in z.namelist() if not n.endswith(".mp4") and other in z.read(n)]',
    'print(json.dumps({"names": z.namelist(), "account": json.loads(z.read("account.json")), "leaks": leaks}))',
  ].join('\n'), file, accounts.a.username], { encoding: 'utf8' }));
  const names: string[] = listing.names;
  expect(JSON.stringify(listing.account), 'account.json describes this account').toContain(username);
  const exportedProjects = new Set(names.filter((name) => name.startsWith('projects/')).map((name) => name.split('/')[1]));
  expect([...exportedProjects], 'the export holds exactly this account\'s project').toEqual([projectId]);
  expect(names).toContain(`projects/${projectId}/project.json`);
  expect(names.some((name) => [...others].some((id) => name.includes(id))), 'no other account\'s data').toBe(false);
  expect(listing.leaks, 'no exported file mentions another account').toEqual([]);
  await info.attach('lifecycle-evidence.json', { contentType: 'application/json',
    body: JSON.stringify({ account: username, exportEntries: names.length, project: projectId }, null, 2) });
});

test('deleting the account refuses sign-in afterwards and leaves other accounts intact', async ({ browser }, info) => {
  const page = await signedIn(browser, info);
  const dialog = await openAccount(page);
  await dialog.getByRole('button', { name: 'Delete account…' }).click();
  await dialog.getByLabel('Type your username to confirm').fill(username);
  await dialog.getByLabel('Password', { exact: true }).fill(password);
  const deleted = page.waitForResponse((response) => response.url().endsWith('/api/account/delete'));
  await dialog.getByRole('button', { name: 'Delete permanently' }).click();
  expect((await deleted).status()).toBe(204);
  await expect(page.getByRole('heading', { name: 'Sign in to Manim Studio' })).toBeVisible({ timeout: 30_000 });
  expect(await loginStatus(page, password), 'the deleted account cannot sign in').toBe(401);
  expect(() => manage('reset', username), 'the operator no longer finds the account').toThrow();

  const other = await newPage(browser, info);
  await signIn(other, hostedAccounts().a);
  expect((await other.request.get('/api/projects')).status(), 'other accounts keep working').toBe(200);
  expect((await other.request.get(`/api/projects/${projectId}`)).status()).toBe(404);
});
