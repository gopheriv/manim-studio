import { execFileSync } from 'node:child_process';
import { resolve } from 'node:path';
import { expect, test } from '@playwright/test';
import { node } from './catalog-helpers';

// Substitute the model output while retaining the application's patch builder.
// The browser still calls the real preview and apply endpoints.
const proposalFixture = `
import json, sys
from app.graph_patches import PatchApplication, apply_graph_patch, propose_patch
from app.schemas import GraphRequest

request = json.load(sys.stdin)
base = GraphRequest.model_validate({key: request[key] for key in ('graph', 'timeline', 'scene')})
candidate = base.model_dump(mode='json', by_alias=True)
candidate['graph']['nodes'] += [
    {'id':'proposal-dot','componentId':'geometry.dot','position':{'x':60,'y':430}},
    {'id':'proposal-show','componentId':'animation.create','position':{'x':330,'y':430}},
]
candidate['graph']['edges'].append({'id':'proposal-wire','source':'proposal-dot','target':'proposal-show'})
start = max((event.start + event.duration for event in base.timeline), default=0)
candidate['timeline'].append({'id':'proposal-event','nodeId':'proposal-show','start':start,'duration':1})
scope = {'projectId':request['projectId'],'sceneId':request['sceneId']}
patch = propose_patch(base, GraphRequest.model_validate(candidate), reason='Reveal a dot after the circle moves.',
                      project_id=scope['projectId'], scene_id=scope['sceneId'])
review = apply_graph_patch(PatchApplication(graph=base.graph, timeline=base.timeline, scene=base.scene, patch=patch, **scope))
print(json.dumps({**review.model_dump(mode='json',by_alias=True),'patch':patch.model_dump(mode='json',by_alias=True),'retrievedComponents':[]}))
`;

test('reviews AI proposals before changing the canvas and rejects stale edits', async ({ page }, testInfo) => {
  await page.route('**/api/health', async (route) => {
    const response = await route.fetch();
    await route.fulfill({ response, json: { ...await response.json(), llmConfigured: true } });
  });
  await page.route('**/api/ai/proposals', async (route) => {
    const result = execFileSync('python', ['-c', proposalFixture], {
      cwd: resolve('services/api'), input: route.request().postData() ?? '{}', encoding: 'utf8',
    });
    await route.fulfill({ json: JSON.parse(result) });
  });

  await page.goto('/');
  const example = page.getByLabel('Load example');
  await expect(example).toBeEnabled();
  await example.selectOption({ label: 'Geometry · Circle transformation' });
  await expect(node(page, 'Circle')).toBeVisible();
  await page.getByRole('button', { name: 'AI Search', exact: true }).click();
  await page.getByPlaceholder('e.g. graph a parabola, move a dot, gravity…').fill('Add a dot at the end');
  const generate = page.getByRole('button', { name: 'Generate graph' });
  const review = page.getByRole('region', { name: 'AI proposal review' });
  const proposedDot = page.locator('.react-flow__node[data-id="proposal-dot"]');
  await generate.click();
  await expect(review.getByText('Add geometry.dot (proposal-dot)')).toBeVisible();
  await expect(proposedDot).toHaveCount(0);
  await review.getByRole('button', { name: 'Reject proposal' }).click();
  await expect(review).toHaveCount(0);
  await expect(proposedDot).toHaveCount(0);

  await generate.click();
  await expect(review).toBeVisible();
  await node(page, 'Circle').click();
  await page.getByRole('spinbutton', { name: 'radius' }).fill('1.5');
  await expect(review.getByRole('button', { name: 'Apply proposal' })).toBeDisabled();
  await expect(proposedDot).toHaveCount(0);
  await review.getByRole('button', { name: 'Reject proposal' }).click();

  await generate.click();
  await expect(review).toBeVisible();
  await review.getByRole('button', { name: 'Preview candidate' }).click();
  await expect(review.getByRole('img', { name: 'Manim preview of the proposed scene' })).toBeVisible({ timeout: 90_000 });
  await expect(proposedDot).toHaveCount(0);
  await page.screenshot({ path: testInfo.outputPath('candidate-preview.png') });
  await review.getByRole('button', { name: 'Apply proposal' }).click();
  await expect(proposedDot).toBeVisible();
  await page.getByRole('button', { name: 'Undo', exact: true }).click();
  await expect(proposedDot).toHaveCount(0);

  await page.getByRole('button', { name: 'Save project' }).click();
  await expect(page.getByText('Saved', { exact: true })).toBeVisible();
  await page.getByRole('button', { name: 'AI Search', exact: true }).click();
  await generate.click();
  await review.getByRole('button', { name: 'Apply and save revision' }).click();
  await expect(proposedDot).toBeVisible();
  await page.getByRole('button', { name: 'History', exact: true }).click();
  await expect(page.getByText('Reveal a dot after the circle moves.')).toBeVisible();
  await page.reload();
  await expect(proposedDot).toBeVisible();
});
