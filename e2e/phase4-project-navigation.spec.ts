import { randomUUID } from 'node:crypto';
import { expect, test } from '@playwright/test';
import type { ProjectDocument } from '../apps/web/src/types';

test.skip(Boolean(process.env.MANIM_STUDIO_E2E_HOSTED_URL), 'Uses a disposable local workspace.');

test('detail retry preserves the boot selection and late responses cannot replace newer work', async ({ page, request }) => {
  const template = (await (await request.get('/api/examples')).json() as ProjectDocument[])[0];
  const made: ProjectDocument[] = [];
  try {
    for (const name of ['First lesson', 'Second lesson', 'Third lesson']) {
      const result = await request.post('/api/projects', { data: { ...template, id: randomUUID(), name } });
      expect(result.status()).toBe(201);
      made.push(await result.json() as ProjectDocument);
    }
    const [first, second, third] = made;
    const key = 'manim-studio.active-workspace-draft.v1';
    await page.addInitScript(([storageKey, id]) => localStorage.setItem(storageKey, 'project:' + id), [key, first.id]);
    const firstUrl = '**/api/projects/' + first.id;
    await page.route(firstUrl, route => route.fulfill({ status: 503, json: { detail: 'Temporary read failure' } }));
    await page.goto('/');
    await expect(page.getByRole('alert')).toContainText('Temporary read failure');
    expect(await page.evaluate(k => localStorage.getItem(k), key)).toBe('project:' + first.id);
    await page.unroute(firstUrl);
    await page.getByRole('button', { name: 'Retry' }).click();
    const name = page.getByLabel('Project name', { exact: true });
    const picker = page.getByLabel('Open project', { exact: true });
    await expect(name).toHaveValue(first.name);
    type HeldWindow = Window & { releaseProjectDetail?: () => void };
    // Delay an already-buffered response. Even if the transport cannot cancel it,
    // the workspace must reject its result after a new user intent.
    await page.evaluate(id => {
      const fetchNow = window.fetch.bind(window);
      window.fetch = async (input, init) => {
        const url = new URL(input instanceof Request ? input.url : String(input), location.origin);
        if (url.pathname !== '/api/projects/' + id) return fetchNow(input, init);
        const response = await fetchNow(input, { ...init, signal: undefined });
        const buffered = new Response(await response.arrayBuffer(), { status: response.status, headers: response.headers });
        return new Promise<Response>(resolve => {
          (window as HeldWindow).releaseProjectDetail = () => {
            delete (window as HeldWindow).releaseProjectDetail;
            resolve(buffered);
          };
        });
      };
    }, second.id);

    async function delayedSelection(action: () => Promise<void>) {
      await picker.selectOption(second.id);
      await expect.poll(() => page.evaluate(() => Boolean((window as HeldWindow).releaseProjectDetail))).toBe(true);
      try { await action(); } finally {
        await page.evaluate(async () => {
          (window as HeldWindow).releaseProjectDetail!();
          await new Promise<void>(resolve => requestAnimationFrame(() => requestAnimationFrame(() => resolve())));
        });
      }
    }

    await delayedSelection(async () => {
      await picker.selectOption(third.id);
      await expect(name).toHaveValue(third.name);
    });
    await expect(name).toHaveValue(third.name);
    await delayedSelection(async () => { await name.fill('Still editing'); });
    await expect(page.getByText(/Your changes have been kept/)).toBeVisible();
    await expect(name).toHaveValue('Still editing');
    await delayedSelection(async () => { await page.getByRole('button', { name: 'New project' }).click(); });
    await expect(name).toHaveValue('Untitled Scene');
    await expect.poll(() => page.evaluate(k => localStorage.getItem(k), key)).toMatch(/^new:/);
  } finally {
    for (const item of made) await request.delete('/api/projects/' + item.id);
  }
});
