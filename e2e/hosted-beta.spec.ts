import { expect, test, type APIResponse, type BrowserContext, type Page } from '@playwright/test';
import { execFileSync } from 'node:child_process';
import { randomUUID } from 'node:crypto';
import { readFileSync } from 'node:fs';
import { COOKIE, accountsFile, csrfHeaders, hostedAccounts, origin, required, sha256, signIn, waitOut429, type Account } from './hosted-helpers';

/*
 * Two-account release suite for an invite-only hosted deployment behind its real HTTPS ingress.
 * See hosted-helpers.ts for the shared configuration. This suite also needs:
 *
 * MANIM_STUDIO_E2E_HOSTED_AI  "enabled" when the deployment has a configured provider, otherwise "disabled"
 */

type Owned = {
  account: Account;
  project: { id: string; name: string; activeSceneId: string; updatedAt: string; graph: unknown; timeline: unknown; scene: unknown };
  render: string;
  artifact: string;
  sha256: string;
  asset?: { id: string; url: string; bytes: Buffer };
  template?: string;
  run?: string;
  revision?: string;
};

const aiMode = process.env.MANIM_STUDIO_E2E_HOSTED_AI;

test.skip(!(origin && accountsFile && aiMode) && !required,
  'Requires an isolated HTTPS deployment, two provisioned accounts with separate credentials, and a declared AI mode.');
test.describe.configure({ mode: 'serial' });

function configuration() {
  const accounts = hostedAccounts({ MANIM_STUDIO_E2E_HOSTED_AI: aiMode });
  if (!['enabled', 'disabled'].includes(aiMode!)) throw new Error('MANIM_STUDIO_E2E_HOSTED_AI must be enabled or disabled.');
  return accounts;
}

/**
 * Hosted runs keep no traces, so record console errors, page errors, navigations and the editor's toast instead.
 * The password, 64-digit hex tokens and the session cookie are redacted before anything is attached.
 */
function watchEditor(page: Page, account: Account) {
  const events: string[] = [];
  const redact = (text: string) => text.split(account.password).join('[password]')
    .replace(/[0-9a-f]{64}/g, '[hex]').replace(/__Host-manim-studio=[^;\s]+/g, '[cookie]');
  page.on('console', (message) => {
    if (message.type() === 'error') events.push(redact(`console: ${message.text()}`));
  });
  page.on('pageerror', (error) => events.push(redact(`pageerror: ${error.stack ?? error.message}`)));
  page.on('framenavigated', (frame) => {
    if (frame === page.mainFrame()) events.push(`navigated: ${new URL(frame.url()).pathname}`);
  });
  return async (label: string) => {
    const toast = (await page.locator('.toast').allTextContents().catch(() => [])).map(redact).join(' | ');
    const picker = await page.getByLabel('Load example')
      .evaluate((element) => (element as HTMLSelectElement).selectedOptions[0]?.textContent ?? null).catch(() => null);
    await test.info().attach(`${label}-editor-diagnostics.json`, { contentType: 'application/json',
      body: JSON.stringify({ toast, picker, events }, null, 2) });
    return toast;
  };
}

async function createAndRender(page: Page, account: Account, name: string, output: string): Promise<Owned> {
  const report = watchEditor(page, account);
  const picker = page.getByLabel('Load example');
  await expect(picker).toBeEnabled();
  await picker.selectOption({ label: 'Geometry · Circle transformation' });
  const projectName = page.getByLabel('Project name');
  try {
    await expect(projectName).toHaveValue('Geometry · Circle transformation (editable copy)');
  } catch (error) {
    const toast = await report(name.replace(/\W+/g, '-'));
    throw new Error(`The example copy did not open in the editor (toast: ${toast || 'none'}). ${(error as Error).message}`);
  }
  await expect(picker).toBeEnabled();
  await projectName.fill(name);
  await expect(projectName).toHaveValue(name);
  const saveResponse = page.waitForResponse((response) =>
    response.request().method() === 'PUT' && /\/api\/projects\/[^/]+$/.test(response.url()), { timeout: 60_000 });
  await page.getByRole('button', { name: 'Save project' }).click();
  const saved = await saveResponse;
  expect(saved.status()).toBe(200);
  const project = await saved.json();
  expect(project.name).toBe(name);
  await expect(page.getByText('Saved', { exact: true })).toBeVisible();
  await expect(page.locator('.toast'), 'a hosted save names the account, not this computer').toHaveText('Project saved to your account.');

  // Reopen from the server, not from the editor's memory.
  await page.reload();
  await expect(page.getByLabel('Open project').locator('option').filter({ hasText: name })).toHaveCount(1);
  await page.getByLabel('Open project').selectOption(project.id);
  await expect(page.getByLabel('Project name')).toHaveValue(name);

  const frame = page.waitForResponse((response) => response.url().endsWith('/api/graphs/preview-frame'), { timeout: 180_000 });
  await page.getByRole('button', { name: 'Preview frame' }).click();
  const preview = await frame;
  expect(preview.ok(), preview.ok() ? undefined : await preview.text()).toBe(true);
  expect(preview.headers()['content-type']).toBe('image/png');

  await page.getByRole('button', { name: 'Render scene' }).click();
  const link = page.getByRole('link', { name: 'Download MP4' });
  await expect(link).toBeVisible({ timeout: 240_000 });
  const artifact = (await link.getAttribute('href'))!;
  const [download] = await Promise.all([page.waitForEvent('download'), link.click()]);
  await download.saveAs(output);
  execFileSync('ffmpeg', ['-v', 'error', '-i', output, '-f', 'null', '-'], { timeout: 60_000 });
  const render = artifact.replace(/\/artifacts$/, '');
  const manifest = await (await page.request.get(`${render}/manifest`)).json();
  const digest = sha256(readFileSync(output));
  expect(manifest.verification.decoded).toBe(true);
  expect(manifest.verification.sha256, 'downloaded MP4 matches its manifest').toBe(digest);
  const job = await (await page.request.get(render)).json();
  expect(job.status).toBe('succeeded');
  const current = await (await page.request.get(`/api/projects/${project.id}`)).json();
  return { account, project: current, render, artifact, sha256: digest };
}

/** Attach one owned record of every other kind: asset, template, AI run and, with AI enabled, a scene revision. */
async function addOwnedRecords(page: Page, owned: Owned) {
  const headers = await csrfHeaders(page.request);
  const { project } = owned;
  const bytes = Buffer.from(`synthetic asset for ${project.name} ${randomUUID()}\n`);
  const upload = await page.request.post(`/api/projects/${project.id}/assets`, {
    headers, multipart: { file: { name: 'synthetic-note.txt', mimeType: 'text/plain', buffer: bytes } },
  });
  expect(upload.status(), await upload.text()).toBe(201);
  const assetUrl = `/api/projects/${project.id}/assets/${(await upload.json()).id}`;
  expect(Buffer.from(await (await page.request.get(assetUrl)).body()).equals(bytes)).toBe(true);
  owned.asset = { id: (await upload.json()).id, url: assetUrl, bytes };

  const template = await page.request.post('/api/library/components', {
    headers, data: { name: `${project.name} template`, description: 'Synthetic release-check template', tags: ['release-check'],
      graph: project.graph, timeline: project.timeline },
  });
  expect(template.status(), await template.text()).toBe(201);
  owned.template = `/api/library/components/${(await template.json()).id}`;

  const runId = randomUUID();
  const proposal = await page.request.post('/api/ai/proposals', {
    headers: { ...headers, 'X-Proposal-Run-ID': runId },
    data: { graph: project.graph, timeline: project.timeline, scene: project.scene, mode: 'generate',
      prompt: 'Draw and animate a circle using Create', issues: [], projectId: project.id, sceneId: project.activeSceneId },
    timeout: 120_000,
  });
  owned.run = `/api/ai/proposal-runs/${runId}`;
  const run = await page.request.get(owned.run);
  expect(run.status(), 'the owner can read its AI run').toBe(200);
  if (aiMode === 'disabled') {
    // The run is still recorded and owned, so isolation is checked even without a provider.
    expect(proposal.status()).toBe(503);
    test.info().annotations.push({ type: 'hosted-gap', description: 'AI disabled: no scene revision was committed.' });
  } else {
    expect(proposal.status(), await proposal.text()).toBe(200);
    const review = await proposal.json();
    const latest = await (await page.request.get(`/api/projects/${project.id}`)).json();
    const commit = await page.request.post(`/api/projects/${project.id}/scenes/${project.activeSceneId}/revisions`, {
      headers, data: { expectedUpdatedAt: latest.updatedAt, patch: review.patch, proposalRunId: runId },
    });
    expect(commit.status(), await commit.text()).toBe(201);
    owned.revision = (await commit.json()).revision.id;
  }
  // The asset upload (and any revision) changed the saved project; later checks compare against this version.
  owned.project = await (await page.request.get(`/api/projects/${project.id}`)).json();
}

async function expectDenied(response: APIResponse, label: string, secret: string) {
  expect(response.status(), label).toBe(404);
  expect(await response.text(), `${label} leaks no owner data`).not.toContain(secret);
}

let a: Owned;
let b: Owned;
let accounts: { a: Account; b: Account };
let contexts: { a: BrowserContext; b: BrowserContext };
let pages: { a: Page; b: Page };

test.beforeAll(async ({ browser }, info) => {
  accounts = configuration();
  const options = { baseURL: origin, ignoreHTTPSErrors: info.project.use.ignoreHTTPSErrors };
  contexts = { a: await browser.newContext(options), b: await browser.newContext(options) };
  pages = { a: await contexts.a.newPage(), b: await contexts.b.newPage() };
});

test.afterAll(async () => {
  await Promise.all([contexts?.a.close(), contexts?.b.close()]);
});

test('rejects anonymous, cross-site and signup requests before sign-in', async ({ playwright }, info) => {
  const anonymous = await playwright.request.newContext({ baseURL: origin, ignoreHTTPSErrors: info.project.use.ignoreHTTPSErrors });
  try {
    expect((await anonymous.get('/api/health')).status()).toBe(200);
    expect((await anonymous.get('/api/projects')).status()).toBe(401);
    expect((await (await anonymous.get('/api/session')).json()).account).toBeNull();
    const credentials = accounts.a;
    const wrong = await waitOut429(() => anonymous.post('/api/session/login', { headers: { Origin: origin! },
      data: { username: credentials.username, password: `${credentials.password}-wrong` } }));
    expect(wrong.status()).toBe(401);
    const crossSite = await waitOut429(() => anonymous.post('/api/session/login', {
      headers: { Origin: 'https://attacker.example' }, data: { username: credentials.username, password: credentials.password } }));
    expect(crossSite.status(), 'login refuses a foreign Origin').toBe(403);
    expect(crossSite.headers()['set-cookie']).toBeUndefined();
    for (const path of ['/api/session/signup', '/api/accounts', '/api/session/register']) {
      expect((await waitOut429(() => anonymous.post(path, { headers: { Origin: origin! }, data: {} }))).status(), path).toBe(401);
    }
  } finally {
    await anonymous.dispose();
  }
});

test('both accounts sign in, create, save, reopen, preview, render and download their own work', async ({}, info) => {
  test.setTimeout(900_000);
  await Promise.all([signIn(pages.a, accounts.a), signIn(pages.b, accounts.b)]);
  for (const page of [pages.a, pages.b]) {
    const headers = await csrfHeaders(page.request);
    const signup = await waitOut429(() => page.request.post('/api/session/signup', { headers, data: {} }));
    expect(signup.status(), 'no public signup route').toBe(404);
    expect((await page.request.get('/api/session')).headers()['cache-control']).toBe('private, no-store');
  }
  const suffix = randomUUID().slice(0, 8);
  // Both accounts render at the same time so the per-account limits and the shared worker are exercised together.
  [a, b] = await Promise.all([
    createAndRender(pages.a, accounts.a, `Release check A ${suffix}`, info.outputPath('account-a.mp4')),
    createAndRender(pages.b, accounts.b, `Release check B ${suffix}`, info.outputPath('account-b.mp4')),
  ]);
  expect(a.project.id).not.toBe(b.project.id);
});

test('each account owns an asset, a template, an AI run and a scene revision', async () => {
  test.setTimeout(300_000);
  await addOwnedRecords(pages.a, a);
  await addOwnedRecords(pages.b, b);
});

test('each account is denied the other account\'s records even with exact IDs', async () => {
  test.setTimeout(300_000);
  for (const [intruder, owner] of [[pages.b, a], [pages.a, b]] as const) {
    const request = intruder.request;
    const headers = await csrfHeaders(request);
    const { project } = owner;
    const projectUrl = `/api/projects/${project.id}`;
    const sceneUrl = `${projectUrl}/scenes/${project.activeSceneId}`;
    const secret = project.name;

    const projects = await (await request.get('/api/projects')).json();
    expect(projects.some((item: { id: string }) => item.id === project.id), 'project list').toBe(false);
    const templates = await (await request.get('/api/library/components')).json();
    expect(templates.some((item: { id: string }) => owner.template!.endsWith(item.id)), 'template list').toBe(false);
    const storage = await (await request.get('/api/account/storage')).json();
    expect(storage.renders.some((item: { id: string }) => owner.render.endsWith(item.id)), 'storage list').toBe(false);

    const reads = [projectUrl, `${projectUrl}/scenes`, sceneUrl, `${sceneUrl}/revisions`, `${projectUrl}/assets`, owner.asset!.url,
      `${projectUrl}/renders`, owner.render, `${owner.render}/logs`, `${owner.render}/manifest`, owner.artifact,
      `${owner.render}/vision-review`, owner.template!, owner.run!];
    for (const url of reads) await expectDenied(await request.get(url), `GET ${url}`, secret);

    const mine = owner === a ? pages.a.request : pages.b.request;
    // A valid body reaches the ownership check instead of stopping at request validation.
    const scene = await (await mine.get(sceneUrl)).json();
    const graph = { graph: project.graph, timeline: project.timeline, scene: project.scene };
    const writes: [string, () => Promise<APIResponse>][] = [
      [`PUT ${projectUrl}`, () => request.put(projectUrl, { headers, data: { ...project, name: 'taken over' } })],
      [`POST ${projectUrl}/scenes`, () => request.post(`${projectUrl}/scenes`, { headers, data: { name: 'Intruder scene' } })],
      [`PUT ${sceneUrl}`, () => request.put(sceneUrl, { headers, data: { ...scene, name: 'taken over' } })],
      [`POST ${sceneUrl}/revisions`, () => request.post(`${sceneUrl}/revisions`, { headers,
        data: { expectedUpdatedAt: project.updatedAt, patch: { base_revision: '0'.repeat(64), operations: [], reason: 'intrusion' } } })],
      [`POST ${projectUrl}/assets`, () => request.post(`${projectUrl}/assets`, { headers,
        multipart: { file: { name: 'intruder.txt', mimeType: 'text/plain', buffer: Buffer.from('intruder') } } })],
      [`DELETE ${owner.asset!.url}`, () => request.delete(owner.asset!.url, { headers })],
      [`DELETE ${owner.template}`, () => request.delete(owner.template!, { headers })],
      [`POST ${owner.render}/cancel`, () => request.post(`${owner.render}/cancel`, { headers })],
      [`DELETE ${owner.render}`, () => request.delete(owner.render, { headers })],
      [`POST ${owner.render}/vision-review`, () => request.post(`${owner.render}/vision-review`, { headers, data: {} })],
      [`POST ${owner.run}/stop`, () => request.post(`${owner.run}/stop`, { headers, data: { status: 'cancelled' } })],
      [`POST ${owner.run}/reject`, () => request.post(`${owner.run}/reject`, { headers })],
      [`POST ${owner.run}/render`, () => request.post(`${owner.run}/render`, { headers })],
      ['POST /api/renders for the other project', () => request.post('/api/renders', { headers,
        data: { ...graph, projectId: project.id, sceneId: project.activeSceneId } })],
      ['POST /api/graphs/compile for the other project', () => request.post('/api/graphs/compile', { headers,
        data: { ...graph, projectId: project.id, sceneId: project.activeSceneId } })],
      ['POST /api/ai/proposals for the other project', () => request.post('/api/ai/proposals', { headers,
        data: { ...graph, mode: 'generate', prompt: 'Intrude', issues: [], projectId: project.id, sceneId: project.activeSceneId } })],
      [`DELETE ${sceneUrl}`, () => request.delete(sceneUrl, { headers })],
      [`DELETE ${projectUrl}`, () => request.delete(projectUrl, { headers })],
    ];
    for (const [label, send] of writes) await expectDenied(await send(), label, secret);

    // Nested references: IDs inside a request body that name the other account's records.
    const patch = { schema_version: 'm2m.patch.v1', base_revision: '0'.repeat(64), operations: [], reason: 'intrusion' };
    await expectDenied(await request.post('/api/graph-patches/apply', { headers,
      data: { ...graph, projectId: project.id, sceneId: project.activeSceneId, patch } }),
    'POST /api/graph-patches/apply for the other scene', secret);
    const ownProject = (owner === a ? b : a).project;
    const borrowedRun = await request.post('/api/renders', { headers, data: { graph: ownProject.graph,
      timeline: ownProject.timeline, scene: ownProject.scene, projectId: ownProject.id, sceneId: ownProject.activeSceneId,
      approvedRunId: owner.run!.split('/').pop() } });
    expect([404, 409], 'an export cannot claim the other account\'s approved AI run').toContain(borrowedRun.status());
    expect(await borrowedRun.text()).not.toContain(secret);
    // The shared search index never holds account templates, so a search cannot surface them.
    const templateName = `${project.name} template`;
    const search = await request.post('/api/ai/search-components', { headers, data: { query: templateName, limit: 30 } });
    expect(search.status()).toBe(200);
    expect(await search.text(), 'search returns no private template').not.toContain(owner.template!.split('/').pop()!);

    // Copying the owner's asset record into the intruder's own project must not expose or delete its bytes.
    const own = owner === a ? b : a;
    const original = await (await request.get(`/api/projects/${own.project.id}`)).json();
    const ownerAsset = (await (await mine.get(`${projectUrl}/assets`)).json())
      .find((item: { id: string }) => item.id === owner.asset!.id);
    const borrowed = await request.put(`/api/projects/${own.project.id}`, { headers,
      data: { ...original, assets: [...original.assets, ownerAsset] } });
    expect([200, 403, 404, 409, 422], 'saving a borrowed asset record').toContain(borrowed.status());
    const kept = await (await request.get(`/api/projects/${own.project.id}`)).json();
    expect(kept.assets.some((item: { id: string }) => item.id === owner.asset!.id), 'a foreign asset record is not stored')
      .toBe(false);
    const smuggled = `/api/projects/${own.project.id}/assets/${owner.asset!.id}`;
    await expectDenied(await request.get(smuggled), `GET borrowed ${smuggled}`, secret);
    await expectDenied(await request.delete(smuggled, { headers }), `DELETE borrowed ${smuggled}`, secret);
    own.project = kept;

    // The owner's records are unchanged after every attempt.
    const reopened = await (await mine.get(projectUrl)).json();
    expect(reopened.name).toBe(project.name);
    expect(reopened.updatedAt).toBe(project.updatedAt);
    expect(Buffer.from(await (await mine.get(owner.asset!.url)).body()).equals(owner.asset!.bytes)).toBe(true);
    expect((await mine.get(owner.template!)).status()).toBe(200);
    expect(sha256(Buffer.from(await (await mine.get(owner.artifact)).body()))).toBe(owner.sha256);
    const ownStorage = await (await mine.get('/api/account/storage')).json();
    expect(ownStorage.renders.some((item: { id: string }) => owner.render.endsWith(item.id)), 'owner storage lists its MP4')
      .toBe(true);
    const revisions = await (await mine.get(`${sceneUrl}/revisions`)).json();
    expect(revisions.map((item: { id: string }) => item.id)).toEqual(owner.revision ? [owner.revision] : []);
  }
});

test('mutating requests need the session\'s own CSRF token and the public Origin', async () => {
  const request = pages.a.request;
  const valid = await csrfHeaders(request);
  const other = await csrfHeaders(pages.b.request);
  const body = { name: 'Synthetic CSRF probe' };
  const projectUrl = `/api/projects/${a.project.id}`;
  const attempts: [string, Record<string, string>][] = [
    ['no CSRF token', { Origin: origin! }],
    ['malformed CSRF token', { Origin: origin!, 'X-CSRF-Token': 'not-a-token' }],
    ['zero CSRF token', { Origin: origin!, 'X-CSRF-Token': '0'.repeat(64) }],
    ['the other account\'s CSRF token', other],
    ['foreign Origin', { ...valid, Origin: 'https://attacker.example' }],
    ['null Origin', { ...valid, Origin: 'null' }],
  ];
  for (const [label, headers] of attempts) {
    expect((await request.post(`${projectUrl}/scenes`, { headers, data: body })).status(), label).toBe(403);
    expect((await request.delete(a.asset!.url, { headers })).status(), label).toBe(403);
  }
  expect((await request.get(a.asset!.url)).status(), 'asset survives rejected deletes').toBe(200);
  const scenes = await (await request.get(`${projectUrl}/scenes`)).json();
  expect(scenes.some((scene: { name: string }) => scene.name === body.name), 'no scene was created').toBe(false);
});

test('signing out revokes the session on the server and leaves the other account signed in', async ({ browser }, info) => {
  test.setTimeout(240_000);
  const page = pages.a;
  const stolen = (await page.context().cookies()).find((item) => item.name === COOKIE)!;
  const staleHeaders = await csrfHeaders(page.request);
  await page.getByRole('button', { name: 'Sign out' }).click();
  await expect(page.getByRole('heading', { name: 'Sign in to Manim Studio' })).toBeVisible();
  expect((await page.request.get(a.artifact)).status()).toBe(401);

  const replay = await browser.newContext({ baseURL: origin, ignoreHTTPSErrors: info.project.use.ignoreHTTPSErrors });
  try {
    await replay.addCookies([stolen]);
    for (const url of ['/api/projects', a.artifact, `${a.render}/manifest`]) {
      expect((await replay.request.get(url)).status(), `replayed cookie: ${url}`).toBe(401);
    }
    expect((await (await replay.request.get('/api/session')).json()).account).toBeNull();
    expect((await replay.request.post(`/api/projects/${a.project.id}/scenes`, { headers: staleHeaders, data: { name: 'stale' } })).status())
      .toBe(401);
  } finally {
    await replay.close();
  }
  expect((await pages.b.request.get(`/api/projects/${b.project.id}`)).status(), 'account B is unaffected').toBe(200);

  // Signing in again reopens the same saved work and its verified MP4.
  await signIn(page, accounts.a);
  await page.getByLabel('Open project').selectOption(a.project.id);
  await expect(page.getByLabel('Project name')).toHaveValue(a.project.name);
  expect(sha256(Buffer.from(await (await page.request.get(a.artifact)).body()))).toBe(a.sha256);
  await info.attach('hosted-evidence.json', {
    contentType: 'application/json',
    body: JSON.stringify({
      origin, ai: aiMode,
      accounts: [a, b].map((owned, index) => ({
        key: index ? 'b' : 'a', projectId: owned.project.id, sceneId: owned.project.activeSceneId, render: owned.render,
        mp4Sha256: owned.sha256, asset: owned.asset?.url, template: owned.template, aiRun: owned.run, revision: owned.revision ?? null,
      })),
    }, null, 2),
  });
});
