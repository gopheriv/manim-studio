import { expect, test } from '@playwright/test';

test('records rejection, draft approval, and a saved revision through the editor', async ({ page, request }, testInfo) => {
  test.skip(process.env.MANIM_STUDIO_E2E_PROPOSALS !== '1', 'Run with the local proposal provider fixture.');
  await page.goto('/');
  await page.getByRole('button', { name: 'New project' }).click();
  const save = page.waitForResponse((response) => response.url().endsWith('/api/projects') && response.request().method() === 'POST');
  await page.getByRole('button', { name: 'Save project' }).click();
  const saved = await save;
  expect(saved.status()).toBe(201);
  const project = await saved.json();
  await expect(page.getByText('Project saved locally.', { exact: true })).toBeVisible();

  const review = page.getByRole('region', { name: 'AI proposal review' });
  const circle = page.locator('.react-flow__node[data-id="reviewed-circle"]');
  const startReview = async () => {
    await page.getByRole('button', { name: 'AI Search', exact: true }).click();
    await page.getByPlaceholder('e.g. graph a parabola, move a dot, gravity…').fill('Draw and animate a circle using Create');
    const ready = page.waitForResponse((response) => response.url().endsWith('/api/ai/proposals') && response.request().method() === 'POST');
    await page.getByRole('button', { name: 'Generate graph' }).click();
    const response = await ready;
    expect(response.ok()).toBe(true);
    const { runId } = await response.json();
    expect(runId).toMatch(/^[0-9a-f-]{36}$/);
    await expect(review).toContainText('Draw a new circle.');
    await expect(circle).toHaveCount(0);
    return `/api/ai/proposal-runs/${runId}`;
  };

  const rejected = await startReview();
  await review.getByRole('button', { name: 'View proposed graph' }).click();
  const graphDialog = page.getByRole('dialog', { name: 'Proposed graph' });
  const candidateGraph = graphDialog.getByRole('region', { name: 'Candidate scene graph' });
  const proposedCircle = candidateGraph.locator('.react-flow__node[data-id="reviewed-circle"]');
  await expect(proposedCircle).toContainText('added', { ignoreCase: true });
  await expect(candidateGraph.locator('.react-flow__edge.proposal-edge-added')).toHaveCount(1);
  await graphDialog.screenshot({ path: testInfo.outputPath('proposal-graph.png') });
  await graphDialog.getByRole('button', { name: 'Focus changed blocks' }).click();
  await expect(proposedCircle).toBeInViewport();
  await expect(proposedCircle).not.toHaveClass(/draggable/);
  await graphDialog.getByRole('button', { name: 'Original', exact: true }).click();
  await expect(graphDialog.getByRole('region', { name: 'Original scene graph' })).toBeVisible();
  await expect(graphDialog.locator('[data-id="reviewed-circle"]')).toHaveCount(0);
  await page.keyboard.press('Escape');
  await expect(graphDialog).toBeHidden();
  await expect(circle).toHaveCount(0);
  await review.getByRole('button', { name: 'Reject proposal' }).click();
  await expect(review).toHaveCount(0);
  expect((await (await request.get(rejected)).json()).status).toBe('rejected');

  const applied = await startReview();
  await review.getByRole('button', { name: 'Apply proposal', exact: true }).click();
  await expect(circle).toHaveCount(1);
  expect((await (await request.get(applied)).json()).status).toBe('applied');
  expect((await (await request.get(`/api/projects/${project.id}`)).json()).graph).toEqual(project.graph);
  await page.getByRole('button', { name: 'Undo', exact: true }).click();
  await expect(circle).toHaveCount(0);
  // Save the restored baseline so the next proposal can create a revision.
  await page.getByRole('button', { name: 'Save project' }).click();
  await expect(page.getByText('Project saved locally.', { exact: true })).toBeVisible();

  const committed = await startReview();
  const queued = page.waitForResponse((response) => response.url().endsWith(`${committed}/render`) && response.request().method() === 'POST');
  const [, replay] = await Promise.all([
    review.getByRole('button', { name: 'Render and check candidate' }).click(),
    request.post(`${committed}/render`),
  ]);
  const render = await queued;
  expect(render.status()).toBe(202);
  const job = await render.json();
  expect(replay.status()).toBe(202);
  expect((await replay.json()).id).toBe(job.id);
  await page.reload();
  await expect(review).toBeVisible();
  await expect(review.getByLabel('Candidate render', { exact: true })).toBeVisible({ timeout: 150_000 });
  await expect(review.getByRole('link', { name: 'Candidate report' })).toBeVisible();
  const manifest = await (await request.get(`/api/renders/${job.id}/manifest`)).json();
  const checked = await (await request.get(committed)).json();
  expect(checked.candidateRenderJobId).toBe(job.id);
  expect(checked.candidateRender.status).toBe('succeeded');
  expect(checked.candidateRender.budgetSeconds).toBeGreaterThan(0);
  expect(Date.parse(manifest.completedAt)).toBeLessThan(Date.parse(checked.candidateRender.budgetDeadline));
  expect(manifest.identity.irDigest).toBe(checked.proposal.ir_digest);
  expect(manifest.visualReport.samples.length).toBeGreaterThan(0);
  expect(manifest.visualReport.irDigest).toBe(checked.proposal.ir_digest);
  const revisionsUrl = `/api/projects/${project.id}/scenes/${project.activeSceneId}/revisions`;
  const revisionSaved = page.waitForResponse((response) => response.url().endsWith(revisionsUrl) && response.request().method() === 'POST');
  await review.getByRole('button', { name: 'Apply and save revision' }).click();
  const response = await revisionSaved;
  expect(response.status()).toBe(201);
  const { revision } = await response.json();
  await expect(circle).toHaveCount(1);
  const run = await (await request.get(committed)).json();
  expect(run.status).toBe('committed');
  expect(run.committedRevisionId).toBe(revision.id);
  expect(run.candidateRenderJobId).toBe(job.id);
  await page.reload();
  await expect(circle).toHaveCount(1);
});

test('reconnects to pending generation for an unsaved scene after reload', async ({ page, request }) => {
  test.skip(process.env.MANIM_STUDIO_E2E_PROPOSALS !== '1', 'Run with the local proposal provider fixture.');
  await page.goto('/');
  await page.getByRole('button', { name: 'New project' }).click();
  await page.getByRole('button', { name: 'AI Search', exact: true }).click();
  await page.getByPlaceholder('e.g. graph a parabola, move a dot, gravity…').fill('Draw and animate a circle using Create after reload');
  const started = page.waitForRequest((entry) => entry.method() === 'POST' && entry.url().endsWith('/api/ai/proposals'));
  let proposalPosts = 0;
  page.on('request', (entry) => {
    if (entry.method() === 'POST' && entry.url().endsWith('/api/ai/proposals')) proposalPosts += 1;
  });
  await page.getByRole('button', { name: 'Generate graph' }).click();
  const id = (await started).headers()['x-proposal-run-id'];
  const url = `/api/ai/proposal-runs/${id}`;
  await expect.poll(async () => (await (await request.get(url)).json()).status).toBe('proposing');
  await page.reload();
  const review = page.getByRole('region', { name: 'AI proposal review' });
  await expect(review).toContainText('Draw a new circle.');
  expect(proposalPosts).toBe(1);
  await expect(page.locator('.react-flow__node[data-id="reviewed-circle"]')).toHaveCount(0);
  await review.getByRole('button', { name: 'Reject proposal' }).click();
  await expect(review).toHaveCount(0);
  expect((await (await request.get(url)).json()).status).toBe('rejected');
  await page.reload();
  await expect(page.getByLabel('Project name')).toHaveValue('Untitled Scene');
  await expect(review).toHaveCount(0);
});

test('repairs overlapping labels in an AI candidate before applying to the editor', async ({ page, request }) => {
  test.skip(process.env.MANIM_STUDIO_E2E_PROPOSALS !== '1', 'Run with the local proposal provider fixture.');
  test.setTimeout(360_000);
  await page.goto('/');
  await page.getByRole('button', { name: 'New project' }).click();
  await page.getByRole('button', { name: 'AI Search', exact: true }).click();
  await page.getByPlaceholder('e.g. graph a parabola, move a dot, gravity…').fill('Show two overlapping Manim Text objects with animation.fade_in and typography.text at the same time');
  const generated = page.waitForResponse((response) => response.url().endsWith('/api/ai/proposals'));
  await page.getByRole('button', { name: 'Generate graph' }).click();
  const original = await generated;
  expect(original.ok(), await original.text()).toBe(true);
  const parent = await original.json();
  const parentUrl = `/api/ai/proposal-runs/${parent.runId}`;
  const review = page.getByRole('region', { name: 'AI proposal review' });
  await review.getByRole('button', { name: 'Render and check candidate' }).click();
  const overlap = review.getByRole('list', { name: 'Candidate visual findings' }).getByRole('listitem').filter({ hasText: 'have overlapping bounds' });
  await expect(overlap).toBeVisible({ timeout: 150_000 });
  const repaired = page.waitForResponse((response) => response.url().endsWith(`${parentUrl}/repair-candidate`));
  await overlap.getByRole('button', { name: 'Propose repair' }).click();
  const repair = await repaired;
  expect(repair.ok(), await repair.text()).toBe(true);
  const child = await repair.json();
  expect(child.patch.base_revision).toBe(parent.patch.base_revision);
  expect(child.timeline).toEqual(parent.timeline);
  const changedNodes = child.graph.nodes.filter((node: { id: string; parameters: unknown }) =>
    JSON.stringify(node.parameters) !== JSON.stringify(parent.graph.nodes.find((item: { id: string }) => item.id === node.id)?.parameters));
  expect(changedNodes.map((node: { id: string }) => node.id)).toEqual([child.visualRepair.changedNodeId]);
  const superseded = await (await request.get(parentUrl)).json();
  expect(superseded.status).toBe('superseded');
  expect(superseded.repairRunId).toBe(child.runId);
  const childUrl = `/api/ai/proposal-runs/${child.runId}`;
  expect((await (await request.get(childUrl)).json()).parentRunId).toBe(parent.runId);
  const { findingIndex: _finding, sourceRevision: _revision, ...base } = repair.request().postDataJSON();
  const application = { ...base, patch: child.patch, proposalRunId: child.runId };
  expect((await request.post('/api/graph-patches/apply', { data: application })).status()).toBe(422);
  expect((await request.post('/api/graph-patches/apply', { data: {
    ...application, patch: { ...child.patch, visualCandidateJobId: superseded.candidateRenderJobId },
  } })).status()).toBe(422);
  const labels = page.locator('.react-flow__node[data-id$="-label"]');
  await expect(labels).toHaveCount(0);
  await page.reload();
  const repairReview = page.getByRole('region', { name: 'Visual repair review' });
  const apply = repairReview.getByRole('button', { name: 'Apply proposal', exact: true });
  await expect(apply).toBeDisabled();
  await repairReview.getByRole('button', { name: 'Render and check candidate' }).click();
  await expect(repairReview.getByText('The original finding did not recur in the candidate samples.')).toBeVisible({ timeout: 150_000 });
  await expect(apply).toBeEnabled();
  await apply.click();
  await expect(labels).toHaveCount(2);
  const applied = await (await request.get(childUrl)).json();
  expect(applied.status).toBe('applied');
  expect(applied.candidateRenderJobId).not.toBe(superseded.candidateRenderJobId);
});
