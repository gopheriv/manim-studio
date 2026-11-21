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

  const finalRender = panel.getByRole('button', { name: 'Render final MP4 · 1080p' });
  const submitted = page.waitForResponse((response) => response.request().method() === 'POST' && response.url().endsWith('/api/renders'));
  await finalRender.click();
  const response = await submitted;
  expect(response.status(), await response.text()).toBe(202);
  const approved = response.request().postDataJSON();
  expect(approved.approvedRunId).toBeTruthy();
  await expect(page.getByLabel('Render quality')).toHaveValue('preview');
  await expect(page.locator('.toast')).toContainText('Render finished. MP4 artifact verified.', { timeout: 300_000 });
  const href = await page.getByRole('link', { name: 'Download MP4' }).getAttribute('href');
  const artifact = await request.get(href!);
  expect(artifact.ok()).toBeTruthy();
  const bytes = await artifact.body();
  expect(bytes.subarray(4, 8).toString('ascii')).toBe('ftyp');
  const manifest = await (await request.get(href!.replace(/artifacts$/, 'manifest'))).json();
  const run = await (await request.get(new URL(`/api/ai/proposal-runs/${approved.approvedRunId}`, response.url()).href)).json();
  expect(manifest.identity.irDigest).toBe(run.proposal.ir_digest);
  expect(manifest.verification.height).toBe(1080);
  expect(manifest.verification.width).toBe(1920);

  for (const change of [
    { projectId: 'new:other' },
    { sceneId: 'other-scene' },
    { scene: { ...approved.scene, background: '#202020' } },
  ]) {
    const stale = await request.post(new URL('/api/renders', response.url()).href, { data: { ...approved, ...change } });
    expect(stale.status()).toBe(409);
  }

  await page.locator('.dock-tab', { hasText: 'AI Search' }).click();
  await expect(finalRender).toBeVisible();
  await page.getByLabel('Render quality').selectOption('production');
  await expect(finalRender).toHaveCount(0);
  await page.getByLabel('Render quality').selectOption('preview');
  await expect(finalRender).toHaveCount(0);
});

test('switching scenes invalidates the previous lesson approval', async ({ page }) => {
  test.skip(process.env.MANIM_STUDIO_E2E_PROPOSALS !== '1', 'Run with the local proposal provider fixture.');
  test.setTimeout(480_000);
  await page.goto('/');
  await page.getByRole('button', { name: 'New project' }).click();
  await page.getByRole('button', { name: 'Create scene', exact: true }).click();
  const scenes = page.getByLabel('Active scene');
  await expect(scenes.locator('option')).toHaveCount(2);
  const [mainScene] = await scenes.selectOption({ label: 'Main' });
  const otherScene = await scenes.locator('option').evaluateAll(
    (options, current) => options.map((option) => (option as HTMLOptionElement).value).find((value) => value !== current)!,
    mainScene,
  );
  await page.locator('.dock-tab', { hasText: 'AI Search' }).click();
  await page.getByPlaceholder('e.g. graph a parabola, move a dot, gravity…').fill('Draw a circle twice to show repetition');
  await page.getByRole('button', { name: 'Create animation' }).click();
  const review = page.getByRole('region', { name: 'AI proposal review' });
  await expect(review).toBeVisible({ timeout: 300_000 });
  await review.getByRole('button', { name: 'Apply proposal' }).click();
  const finalRender = page.getByRole('button', { name: 'Render final MP4 · 1080p' });
  await expect(finalRender).toBeVisible();
  await scenes.selectOption(otherScene);
  await expect(scenes).toHaveValue(otherScene);
  await expect(finalRender).toHaveCount(0);
  await scenes.selectOption(mainScene);
  await expect(finalRender).toHaveCount(0);
});

test('checks the layout of the current scene without rendering', async ({ page }) => {
  await page.goto('/');
  await page.getByRole('button', { name: 'New project' }).click();
  await page.getByRole('button', { name: 'Check layout' }).click();
  const summary = page.getByRole('status', { name: 'Layout check' });
  await expect(summary).toContainText('Layout check passed');
  await expect(summary).toContainText('blocks estimated');
});
