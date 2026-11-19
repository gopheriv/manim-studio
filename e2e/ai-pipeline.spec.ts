import { expect, test } from '@playwright/test';

test('creates an animation from one prompt: storyboard, twin, preview, vision, review, apply and final MP4', async ({ page, request }) => {
  test.skip(process.env.MANIM_STUDIO_E2E_PROPOSALS !== '1', 'Run with the local proposal provider fixture.');
  test.setTimeout(480_000);
  await page.goto('/');
  await page.getByRole('button', { name: 'New project' }).click();
  await page.locator('.dock-tab', { hasText: 'AI Search' }).click();
  await page.getByPlaceholder('e.g. graph a parabola, move a dot, gravity…').fill('Draw a circle twice to show repetition');
  await page.getByRole('button', { name: 'Create animation' }).click();

  const panel = page.getByRole('region', { name: 'AI animation pipeline' });
  await expect(panel).toBeVisible();
  await expect(panel.getByText('Fixture storyboard')).toBeVisible({ timeout: 60_000 });
  const review = page.getByRole('region', { name: 'AI proposal review' });
  await expect(review).toBeVisible({ timeout: 300_000 });

  // Every stage completed and its evidence is shown.
  await expect(panel.getByRole('list', { name: 'Pipeline stages' }).locator('.stage-done')).toHaveCount(6);
  await expect(panel.getByText('Draw another circle', { exact: true })).toBeVisible();
  await expect(panel).toContainText('VISUAL TWIN · passed');
  await expect(panel).toContainText('PREVIEW · succeeded');
  await expect(panel).toContainText('VISION · clear · fixture-proposal');
  // The lesson status and each claim's own outcome: nothing checks the fixture's claim, so it is not reported as verified.
  const lesson = panel.getByRole('status', { name: 'Lesson status' });
  await expect(lesson).toContainText('Complete lesson');
  await expect(lesson).toContainText('1 verified · 0 disproved · 1 not checked');
  const claims = panel.getByRole('list', { name: 'Claims in Draw another circle' });
  await expect(claims.getByRole('listitem').nth(0)).toHaveText(/Both circles have the same radius\s*not checked/);
  // The planned check is added by the pipeline and says what it tested.
  await expect(claims.getByRole('listitem').nth(1)).toHaveText(/1 \+ 1 = 2 shapes\s*checks 1 \+ 1 = 2\s*verified/);
  await expect(panel).not.toContainText('verified claim');
  await expect(review.getByRole('list', { name: 'Proposed edits' }).getByRole('listitem')).not.toHaveCount(0);

  await review.getByRole('button', { name: 'Apply proposal' }).click();
  await expect(page.locator('.toast')).toContainText('Applied the proposed edits.');
  await expect(page.locator('.canvas-location small')).toContainText('8 nodes');  // 3 starter blocks + 2 per beat + 1 check

  await panel.getByRole('button', { name: 'Render final MP4 · 1080p' }).click();
  await expect(page.getByLabel('Render quality')).toHaveValue('production');
  await expect(page.locator('.toast')).toContainText('Render finished. MP4 artifact verified.', { timeout: 300_000 });
  const href = await page.getByRole('link', { name: 'Download MP4' }).getAttribute('href');
  const artifact = await request.get(href!);
  expect(artifact.ok()).toBeTruthy();
  const bytes = await artifact.body();
  expect(bytes.subarray(4, 8).toString('ascii')).toBe('ftyp');
  const manifest = await (await request.get(href!.replace(/artifacts$/, 'manifest'))).json();
  expect(manifest.verification.height).toBe(1080);
});

test('checks the layout of the current scene without rendering', async ({ page }) => {
  await page.goto('/');
  await page.getByRole('button', { name: 'New project' }).click();
  await page.getByRole('button', { name: 'Check layout' }).click();
  const summary = page.getByRole('status', { name: 'Layout check' });
  await expect(summary).toContainText('Layout check passed');
  await expect(summary).toContainText('blocks estimated');
});
