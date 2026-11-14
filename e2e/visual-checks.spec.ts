import { expect, test } from '@playwright/test';
import { randomUUID } from 'node:crypto';

test('locates an offscreen object and verifies a wider camera frame', async ({ page }, testInfo) => {
  test.setTimeout(360_000);
  await page.goto('/');
  const examples = page.getByLabel('Load example');
  await expect(examples).toBeEnabled();
  await examples.selectOption({ label: 'Animation · Overlap motion and style' });
  const movingDot = page.locator('.react-flow__node[data-id="moving_dot"]');
  await expect(movingDot).toBeVisible();
  await page.locator('.react-flow__controls-fitview').click();
  await page.locator('.react-flow__node[data-id="shift"]').click({ timeout: 12_000 });
  const offset = page.getByRole('spinbutton', { name: 'Shift x', exact: true });
  await expect(offset).toHaveValue('6');
  await offset.fill('12');
  const started = page.waitForRequest((request) => request.method() === 'POST' && request.url().endsWith('/api/renders'));
  await page.getByRole('button', { name: 'Render scene' }).click();
  const original = (await started).postDataJSON();
  await expect(page.getByRole('link', { name: 'Download MP4' })).toBeVisible({ timeout: 150_000 });
  await page.getByRole('button', { name: /^Visual checks/ }).click();

  const report = page.getByRole('dialog', { name: 'Visual checks' });
  const finding = report.getByRole('list', { name: 'Visual findings' }).getByRole('listitem')
    .filter({ hasText: 'moving_dot is estimated to be outside the camera view' });
  await expect(finding).toContainText('Geometry estimate');
  await expect(report.getByRole('list', { name: 'Assessment coverage' })).toContainText('No vision model was called');
  const jump = finding.getByRole('button', { name: /^View / });
  const time = Number((await jump.innerText()).match(/[\d.]+/)?.[0]);
  await jump.click();
  await expect(report).toBeHidden();
  await expect(movingDot).toHaveClass(/\bselected\b/);
  await expect.poll(async () => Math.abs(await page.locator('.preview-stage video').evaluate((video: HTMLVideoElement) => video.currentTime) - time))
    .toBeLessThan(.06);

  await page.getByRole('button', { name: /^Visual checks/ }).click();
  const measured = report.getByRole('listitem').filter({ hasText: 'The measured bounds of moving_dot extend outside the camera frame.' });
  await expect(measured).toBeVisible();
  const proposed = page.waitForResponse((response) => response.request().method() === 'POST' && response.url().endsWith('/visual-repair'));
  await measured.getByRole('button', { name: 'Propose repair' }).click();
  const proposalResponse = await proposed;
  expect(proposalResponse.ok(), await proposalResponse.text()).toBe(true);
  const proposal = await proposalResponse.json();
  expect(proposal.visualRepair.strategy).toBe('viewport');
  expect(proposal.patch.operations).toEqual([expect.objectContaining({ op: 'update_scene_settings' })]);
  expect(proposal.scene.frameWidth).toBeGreaterThan(original.scene.frameWidth);
  expect(proposal.graph.nodes.find((node: { id: string }) => node.id === 'shift').parameters.x).toBe(12);
  expect(proposal.timeline).toMatchObject(original.timeline);

  const review = page.getByRole('region', { name: 'Visual repair review' });
  const apply = review.getByRole('button', { name: 'Apply proposal', exact: true });
  await expect(apply).toBeDisabled();
  await review.getByRole('button', { name: 'Render and check candidate' }).click();
  await expect(review.getByRole('status', { name: 'Candidate render progress' })).toBeVisible();
  await expect(review.getByRole('status')).toContainText('The original finding did not recur in the candidate samples.', { timeout: 165_000 });
  await expect(review.getByLabel('Candidate render')).toBeVisible();
  await expect(apply).toBeEnabled();
  await page.screenshot({ path: testInfo.outputPath('verified-camera-framing.png') });
  await apply.click();
  await expect(page.getByText('Applied the proposed edits.')).toBeVisible();
  await expect(page.getByText('STALE OUTPUT', { exact: true })).toBeVisible();
});

test('shows native overlap evidence and verifies a visual repair before applying it', async ({ page }, testInfo) => {
  test.setTimeout(360_000);
  const ids = ['first_label', 'second_label'];
  const now = new Date().toISOString();
  const document = {
    schemaVersion: '1.0.0', id: randomUUID(), name: 'Overlapping labels', createdAt: now, updatedAt: now,
    graph: {
      schemaVersion: '1.0.0',
      nodes: [
        ...ids.map((id, index) => ({ id, componentId: 'typography.text', parameters: { text: `Label ${index + 1}` }, position: { x: 80, y: 80 + 140 * index } })),
        ...ids.map((id, index) => ({ id: `show_${id}`, componentId: 'animation.fade_in', position: { x: 320, y: 80 + 140 * index } })),
        { id: 'hold', componentId: 'animation.wait', position: { x: 560, y: 220 } },
      ],
      edges: ids.map((id) => ({ id: `wire_${id}`, source: id, target: `show_${id}` })),
    },
    timeline: [...ids.map((id) => ({ id: `event_${id}`, nodeId: `show_${id}`, start: 0, duration: .5 })),
      { id: 'event_hold', nodeId: 'hold', start: .5, duration: .5 }],
    scene: { frameWidth: 8, frameHeight: 4.5, frameRate: 12, pixelWidth: 320, pixelHeight: 180 },
  };
  await page.goto('/');
  await expect(page.getByLabel('Load example')).toBeEnabled();
  await page.locator('input[type="file"][accept="application/json,.json"]').setInputFiles({
    name: 'overlapping-labels.json', mimeType: 'application/json', buffer: Buffer.from(JSON.stringify(document)),
  });
  await expect(page.getByLabel('Project name')).toHaveValue('Overlapping labels');
  const started = page.waitForRequest((request) => request.method() === 'POST' && request.url().endsWith('/api/renders'));
  await page.getByRole('button', { name: 'Render scene' }).click();
  const sceneId = (await started).postDataJSON().sceneId;
  await expect.poll(() => page.evaluate(() => {
    const key = localStorage.getItem('manim-studio.active-workspace-draft.v1');
    const stored = key && localStorage.getItem(`manim-studio.workspace-draft.v1:${encodeURIComponent(key)}`);
    return stored ? JSON.parse(stored).project.activeSceneId : undefined;
  })).toBe(sceneId);
  await expect(page.getByRole('link', { name: 'Download MP4' })).toBeVisible({ timeout: 160_000 });
  await page.getByRole('button', { name: /^Visual checks/ }).click();
  const report = page.getByRole('dialog', { name: 'Visual checks' });
  const overlap = report.getByRole('listitem').filter({ hasText: 'Labels first_label and second_label have overlapping bounds' });
  await expect(overlap).toContainText('Manim label bounds');
  await expect(report.getByRole('list', { name: 'Assessment coverage' })).toContainText(/Checked Compared [1-9]\d* stable object pairs/);
  await page.screenshot({ path: testInfo.outputPath('label-overlap-report.png') });
  await overlap.getByRole('button', { name: /^View / }).click();
  await expect(page.locator('.react-flow__node[data-id="first_label"]')).toHaveClass(/\bselected\b/);

  await page.getByRole('button', { name: /^Visual checks/ }).click();
  const proposed = page.waitForResponse((response) => response.request().method() === 'POST' && response.url().endsWith('/visual-repair'));
  await overlap.getByRole('button', { name: 'Propose repair' }).click();
  const proposalResponse = await proposed;
  expect(proposalResponse.ok()).toBe(true);
  const proposal = await proposalResponse.json();
  expect(proposal.visualRepair.baselineFindings).toEqual(expect.arrayContaining([expect.objectContaining({ code: 'visual.label_overlap' })]));
  const review = page.getByRole('region', { name: 'Visual repair review' });
  const apply = review.getByRole('button', { name: 'Apply proposal', exact: true });
  await expect(review.getByRole('list', { name: 'Proposed edits' }).getByRole('listitem')).toHaveCount(1);
  await expect(apply).toBeDisabled();
  await review.getByRole('button', { name: 'Render and check candidate' }).click();
  await expect(review.getByRole('status')).toContainText('The original finding did not recur in the candidate samples.', { timeout: 165_000 });
  const candidate = review.getByLabel('Candidate render');
  await expect(candidate).toBeVisible();
  await expect.poll(() => candidate.evaluate((video: HTMLVideoElement, time: number) =>
    !video.seeking && video.readyState >= 2 && Math.abs(video.currentTime - time) < .01, proposal.visualRepair.finding.time)).toBe(true);
  await expect(apply).toBeEnabled();
  await page.screenshot({ path: testInfo.outputPath('verified-visual-repair.png') });
  await apply.click();
  await expect(page.getByText('Applied the proposed edits.')).toBeVisible();
  await expect(page.getByText('STALE OUTPUT', { exact: true })).toBeVisible();
});
