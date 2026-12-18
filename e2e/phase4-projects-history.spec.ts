import { execFileSync } from 'node:child_process';
import { randomUUID } from 'node:crypto';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { expect, test, type APIRequestContext, type Page } from '@playwright/test';
import type { ProjectDocument } from '../apps/web/src/types';

test.skip(Boolean(process.env.MANIM_STUDIO_E2E_HOSTED_URL), 'Local disposable SQLite/browser projects only.');

async function makeProject(request: APIRequestContext, name: string) {
  const examples = await request.get('/api/examples');
  expect(examples.ok()).toBe(true);
  const sample = (await examples.json() as ProjectDocument[]).find(p => p.name.includes('Overlap motion and style'));
  expect(sample).toBeTruthy();
  const created = await request.post('/api/projects', { data: { ...sample, id: randomUUID(), name } });
  expect(created.status()).toBe(201);
  return await created.json() as ProjectDocument;
}

async function startAt(page: Page, id: string) {
  await page.addInitScript(project => {
    const key = 'manim-studio.active-workspace-draft.v1';
    if (!localStorage.getItem(key)) localStorage.setItem(key, 'project:' + project);
  }, id);
  await page.goto('/');
}

test('the picker loads only summaries and one document, preserving a local edit through a failed switch', async ({ page, request }) => {
  const a = await makeProject(request, 'QA alpha');
  const b = await makeProject(request, 'QA beta');
  const c = await makeProject(request, 'QA gamma');
  try {
    const detail: string[] = [], lists: URL[] = [];
    page.on('request', req => {
      const url = new URL(req.url());
      if (req.method() !== 'GET') return;
      if (url.pathname === '/api/projects') lists.push(url);
      const match = url.pathname.match(/^\/api\/projects\/([^/]+)$/);
      if (match) detail.push(match[1]);
    });
    const summary = page.waitForResponse(res => new URL(res.url()).pathname === '/api/projects');
    await startAt(page, a.id);
    const rows = await (await summary).json();
    for (const id of [a.id, b.id, c.id]) {
      const row = rows.find((p: {id: string}) => p.id === id);
      expect(Object.keys(row).sort()).toEqual(['id', 'name', 'sceneCount', 'updatedAt']);
    }
    const picker = page.getByLabel('Open project', { exact: true });
    const name = page.getByLabel('Project name', { exact: true });
    await expect(name).toHaveValue(a.name);
    expect([...new Set(detail)]).toEqual([a.id]);
    expect(lists.every(url => ['1','true'].includes(url.searchParams.get('summary') ?? ''))).toBe(true);
    await name.fill('QA unsaved alpha');
    await name.press('Tab');
    await page.route('**/api/projects/' + b.id, route => route.fulfill({
      status: 503, contentType: 'application/json', body: JSON.stringify({ detail: 'Temporary fixture outage' }),
    }));
    await picker.selectOption(b.id);
    await expect(page.getByText(/Could not open.*QA beta/i)).toBeVisible();
    await expect(name).toHaveValue('QA unsaved alpha');
    expect(await page.evaluate(() => localStorage.getItem('manim-studio.active-workspace-draft.v1'))).toBe('project:' + a.id);
    await page.unroute('**/api/projects/' + b.id);
    await picker.selectOption(b.id);
    await expect(name).toHaveValue(b.name);
    const readsBeforeDraft = detail.length;
    await picker.selectOption(a.id);
    await expect(name).toHaveValue('QA unsaved alpha');
    await expect(page.getByText(/Recovered unsaved changes in QA alpha/)).toBeVisible();
    expect(detail.length).toBe(readsBeforeDraft);
    await page.reload();
    await expect(name).toHaveValue('QA unsaved alpha');
    expect(detail.length).toBe(readsBeforeDraft);
    expect(detail).not.toContain(c.id);
    expect((await (await request.get('/api/projects/' + a.id)).json()).name).toBe(a.name);
  } finally {
    for (const p of [a, b, c]) await request.delete('/api/projects/' + p.id);
  }
});

function seedHistory(project: string, other: string, verified: string) {
  // The Playwright runner owns this temporary database. Never open a configured, reused, or live DB:
  // require the runner's PID, an existing file and this test's freshly created, verified render.
  const path = join(tmpdir(), 'manim-studio-playwright-' + process.ppid, 'manim_studio.db');
  const python = process.env.MANIM_STUDIO_E2E_PYTHON?.replace(/^"|"$/g, '')
    ?? (process.platform === 'win32' ? 'services/api/.venv/Scripts/python.exe' : 'services/api/.venv/bin/python');
  execFileSync(python, ['-c', [
    'from sqlite3 import connect',
    'from pathlib import Path',
    'from datetime import datetime, timedelta',
    'from uuid import uuid4',
    'import sys',
    'path,a,b,job=sys.argv[1:]',
    "db=connect(Path(path).resolve(strict=True).as_uri()+'?mode=rw', uri=True)",
    "row=db.execute('SELECT owner_id,created_at FROM render_jobs WHERE id=? AND project_id=? AND status=?', (job,a,'succeeded')).fetchone()",
    "assert row and db.execute('SELECT id FROM projects WHERE id=?', (b,)).fetchone(), 'Not the test-owned database'",
    'stamp=(datetime.fromisoformat(row[1])+timedelta(seconds=1)).isoformat(sep=" ", timespec="microseconds")',
    'with db:',
    ' for project,total in [(a,53),(b,1)]:',
    '  for i in range(total):',
    "   db.execute('INSERT INTO render_jobs(id,project_id,owner_id,status,quality,created_at,updated_at,message,request_data,cancel_requested,logs_path) VALUES (?,?,?,?,?,?,?,?,?,?,?)',(str(uuid4()),project,row[0],'failed','preview',stamp,stamp,'p4-fixture:'+project+':'+str(i),'{}',0,''))",
    'db.close()',
  ].join('\n'), path, project, other, verified], { timeout: 15_000 });
}

test('history stays lazy, pages tied timestamps without duplicates, isolates projects and reopens a verified MP4', async ({ page, request }, info) => {
  const a = await makeProject(request, 'QA video');
  const b = await makeProject(request, 'QA other video');
  try {
    await startAt(page, a.id);
    await expect(page.getByLabel('Project name')).toHaveValue(a.name);
    await page.getByRole('button', { name: 'Render scene', exact: true }).click();
    const link = page.getByRole('link', { name: /Download MP4/ });
    await expect(link).toBeVisible({ timeout: 180_000 });
    const artifact = (await link.getAttribute('href'))!;
    const id = /\/renders\/([^/]+)\//.exec(artifact)![1];
    seedHistory(a.id, b.id, id);

    const requested: URL[] = [], pages: URL[] = [];
    page.on('request', req => {
      const url = new URL(req.url());
      if (/^\/api\/projects\/[^/]+\/renders$/.test(url.pathname)) requested.push(url);
    });
    // In dev, React StrictMode detaches/re-attaches observers; the abandoned request is not a delivered page.
    page.on('response', res => {
      const url = new URL(res.url());
      if (res.status() === 200 && /^\/api\/projects\/[^/]+\/renders$/.test(url.pathname)) pages.push(url);
    });
    await page.reload();
    await expect(page.getByLabel('Project name')).toHaveValue(a.name);
    await expect(page.getByRole('button', { name: 'History', exact: true })).toBeEnabled();
    expect(requested).toEqual([]);
    await page.getByRole('button', { name: 'History', exact: true }).click();
    const rows = page.locator('.render-history-row');
    await expect(rows).toHaveCount(50);
    expect(pages).toHaveLength(1);
    expect(pages[0].searchParams.has('cursor')).toBe(false);
    await expect(rows.filter({ hasText: b.id })).toHaveCount(0);
    await expect(rows.locator('a[download]')).toHaveCount(0);
    await page.getByRole('button', { name: 'Load older renders' }).click();
    await expect(rows).toHaveCount(54);
    expect(pages).toHaveLength(2);
    expect(pages[1].searchParams.get('cursor')).toBeTruthy();
    await expect(page.getByRole('button', { name: 'Load older renders' })).toHaveCount(0);
    expect(new Set(await rows.locator('small').allTextContents()).size).toBe(54);
    const last = rows.last();
    await expect(last.getByRole('link', { name: 'MP4' })).toHaveAttribute('href', artifact);
    await last.locator('.render-history-main').click();
    await expect(link).toHaveAttribute('href', artifact);
    const manifest = await request.get((await last.getByRole('link', { name: 'Manifest' }).getAttribute('href'))!);
    expect((await manifest.json()).verification.decoded).toBe(true);
    const pending = page.waitForEvent('download');
    await link.click();
    const download = await pending;
    const saved = info.outputPath('retained.mp4');
    await download.saveAs(saved);
    execFileSync('ffmpeg', ['-v','error','-i', saved,'-f','null','-'], { timeout: 30_000 });
    await page.getByLabel('Open project').selectOption(b.id);
    await expect(page.getByLabel('Project name')).toHaveValue(b.name);
    await page.getByRole('button', { name: 'History', exact: true }).click();
    await expect(rows).toHaveCount(1);
    await expect(rows.first()).toContainText('p4-fixture:' + b.id);
    await expect(page.locator('.render-history-list a[download]')).toHaveCount(0);
    await expect(link).toHaveCount(0);
  } finally {
    for (const p of [a, b]) await request.delete('/api/projects/' + p.id);
  }
});
