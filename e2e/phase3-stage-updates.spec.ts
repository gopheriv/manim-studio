import { expect, test, type Page } from '@playwright/test';
import { choose, menuButton } from './catalog-helpers';

async function openOverlap(page: Page) {
  await page.goto('/');
  await expect(menuButton(page, 'Open')).toBeEnabled();
  await choose(page, 'Open', /Overlap motion and style/);
  // The old project stays on screen until the copy has opened.
  await expect(page.getByLabel('Project name')).toHaveValue(/Overlap motion and style/);
  await expect(page.getByRole('status').filter({ hasText: 'Opening example' })).toBeHidden();
}

test('buffered stage: a delayed batch cannot overwrite a newer paused seek or edited scene', async ({ page }) => {
  await openOverlap(page);
  await page.getByLabel('Preview mode').selectOption('approximate');
  const slider = page.getByLabel('Timeline playhead');
  await slider.fill('0.45');
  await expect(page.getByLabel('Approximate geometry at 0.45 seconds')).toBeVisible();

  let finish!: () => void;
  const hold = new Promise<void>((resolve) => { finish = resolve; });
  let arrived!: () => void;
  const hasBatch = new Promise<void>((resolve) => { arrived = resolve; });
  let first = true;
  let finished!: () => void;
  const settled = new Promise<void>((resolve) => { finished = resolve; });
  // A scene that the server still has is asked for by its digest instead of being sent again.
  await page.route(/\/api\/graphs\/evaluate-(batch|digest)$/, async (route) => {
    const body = route.request().postDataJSON();
    if (!first || body.times.length < 2) { await route.continue(); return; }
    first = false;
    const response = await route.fetch();
    expect(response.ok()).toBeTruthy();
    arrived();
    await hold;
    try {
      await route.fulfill({ response });
    } finally {
      finished();
    }
  });
  try {
    await page.getByRole('button', { name: 'Play timeline', exact: true }).click();
    await hasBatch;
    await page.getByRole('button', { name: 'Pause playback', exact: true }).click();
    await slider.fill('2.8');
    const shift = page.locator('.react-flow__node[data-id="shift"]');
    await shift.focus();
    await shift.press('Enter');
    await page.getByRole('spinbutton', { name: 'Shift x', exact: true }).fill('12');
    const target = page.getByLabel('Approximate geometry at 2.80 seconds');
    await expect(target).toBeVisible();
    // Moving the orange dot from x=3 to x=9 pushes it outside the 14-unit stage.
    await expect(page.getByRole('button', { name: /^Framing/ })).toHaveText('Framing (1)');
    finish();
    await settled;
    await page.evaluate(() => new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve))));
    await expect(target).toBeVisible();
    await expect(page.getByRole('button', { name: /^Framing/ })).toHaveText('Framing (1)');
  } finally {
    finish();
  }
});

for (const fallback of [false, true]) {
  test(`real render reaches verified MP4 via ${fallback ? 'polling after a stream error' : 'status stream'}`, async ({ page, request }) => {
    await openOverlap(page);
    // Distinct geometry keeps the fallback case independent of the first render's artifact cache.
    const shift = page.locator('.react-flow__node[data-id="shift"]');
    await shift.focus();
    await shift.press('Enter');
    await page.getByRole('spinbutton', { name: 'Shift x', exact: true }).fill(fallback ? '5.4' : '5.6');
    let polls = 0;
    let requests = 0;
    page.on('request', (item) => {
      const path = new URL(item.url()).pathname;
      if (item.method() === 'GET' && /^\/api\/renders\/[^/]+$/.test(path)) polls += 1;
      if (item.method() === 'GET' && path.endsWith('/events')) requests += 1;
    });
    if (fallback) await page.route('**/api/renders/*/events', (route) => route.abort('connectionreset'));
    const opened = !fallback ? page.waitForResponse((res) =>
      new URL(res.url()).pathname.endsWith('/events') && res.status() === 200, { timeout: 60_000 }) : null;
    await page.getByRole('button', { name: 'Render scene' }).click();
    if (opened) expect((await opened).headers()['content-type']).toContain('text/event-stream');
    await expect(page.getByRole('link', { name: 'Download MP4' })).toBeVisible({ timeout: 180_000 });
    expect(requests).toBeGreaterThan(0);
    if (fallback) expect(polls).toBeGreaterThan(0);
    else expect(polls).toBe(0);
    const path = await page.getByRole('link', { name: 'Manifest', exact: true }).getAttribute('href');
    expect(path).toBeTruthy();
    const manifest = await request.get(path!);
    expect(manifest.ok()).toBeTruthy();
    expect((await manifest.json()).verification.decoded).toBe(true);
  });
}
