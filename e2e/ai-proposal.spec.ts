import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { expect, test } from '@playwright/test';
import type { ProjectDocument } from '../apps/web/src/types';
import { choose, menuButton, node, openAsk, openExample } from './catalog-helpers';
import { runPython } from './python';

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

const repairFixture = `
import json, os, sys, tempfile
from contextlib import ExitStack
from unittest.mock import Mock, patch

with tempfile.TemporaryDirectory() as isolated, ExitStack() as cleanup:
    os.environ['MANIM_STUDIO_DATA_DIR'] = isolated
    from app.db import dispose_engines

    # Close pooled Windows handles before TemporaryDirectory removes the SQLite file.
    cleanup.callback(dispose_engines)
    from app.routers.ai import ai_proposal
    from app.graph_patches import AIProposalRequest
    from app.schemas import RepairEdits

    request = AIProposalRequest.model_validate(json.load(sys.stdin))
    assert any(issue.node_id == 'parabola' and 'expression' in issue.parameters for issue in request.issues)
    provider = Mock()
    provider.repair.return_value = RepairEdits.model_validate({
        'nodes': [{'nodeId': 'parabola', 'parameters': [{'name': 'expression', 'value': 'x**2'}]}],
        'summary': 'Restore the quadratic expression.',
    })
    with patch('app.routers.ai.configured_provider', return_value=provider):
        result = ai_proposal(request)
    print(result.model_dump_json(by_alias=True))
`;

test('finds a typed input through local registry search and adds it to the canvas', async ({ page }) => {
  await page.goto('/');
  await openAsk(page);
  await page.getByRole('textbox', { name: 'Describe a change' }).fill('physics.force_to_acceleration');
  await page.getByRole('button', { name: 'Find blocks' }).click();
  const mass = page.locator('.search-results button').filter({ has: page.getByText('Mass', { exact: true }) });
  await expect(mass).toContainText('An input it needs');
  await expect(mass).toHaveAttribute('title', /Manim Studio component registry/);
  await mass.click();
  await expect(node(page, 'Mass')).toBeVisible();
});

for (const status of ['cancelled', 'superseded'] as const) {
  test(`records a pending proposal as ${status} and releases the editor`, async ({ page }) => {
    await page.route('**/api/health', async (route) => {
      const response = await route.fetch();
      await route.fulfill({ response, json: { ...await response.json(), llmConfigured: true } });
    });
    let release!: () => void;
    const delayed = new Promise<void>((resolve) => { release = resolve; });
    await page.route('**/api/ai/proposals', async (route) => {
      await delayed;
      await route.abort().catch(() => undefined);
    });
    try {
      await page.goto('/');
      await openAsk(page);
      await page.getByRole('textbox', { name: 'Describe a change' }).fill('Draw a circle');
      const generate = page.getByRole('button', { name: 'Propose the change' });
      const started = page.waitForRequest((request) => request.url().endsWith('/api/ai/proposals') && request.method() === 'POST');
      await generate.click();
      const runId = (await started).headers()['x-proposal-run-id'];
      expect(runId).toMatch(/^[0-9a-f-]{36}$/);
      const url = `/api/ai/proposal-runs/${runId}`;
      const stopped = page.waitForResponse((response) => response.url().endsWith(`${url}/stop`), { timeout: 15_000 });
      if (status === 'cancelled') {
        await page.getByRole('button', { name: 'Cancel proposal' }).click();
      } else {
        await page.locator('.react-flow__node[data-id="circle"]').click({ timeout: 10_000 });
        await page.getByRole('spinbutton', { name: 'radius' }).fill('1.75');
      }
      const response = await stopped;
      expect(response.ok()).toBe(true);
      expect((await response.json()).status).toBe(status);
      const stored = await page.request.get(url);
      expect((await stored.json()).status).toBe(status);
      await expect(generate).toBeEnabled();
      await expect(page.getByRole('region', { name: 'AI proposal review' })).toHaveCount(0);
    } finally {
      release();
    }
  });
}

test('finds registered blocks from a Russian prompt without a model call', async ({ page }) => {
  await page.goto('/');
  await openAsk(page);
  await page.getByRole('textbox', { name: 'Describe a change' })
    .fill('Хочу построить параболу, сделать сдвиг вверх и показать формулу');
  const searched = page.waitForResponse((response) => response.url().endsWith('/api/ai/search-components'));
  await page.getByRole('button', { name: 'Find blocks' }).click();
  const response = await searched;
  expect(response.ok()).toBe(true);
  expect((await response.json()).every((result: { retrievalMode: string }) => result.retrievalMode === 'bm25')).toBe(true);
  const results = page.locator('.search-results');
  for (const name of ['Function Graph', 'Shift', 'Math Formula']) {
    await expect(results.getByText(name, { exact: true })).toBeVisible();
  }
  const formula = results.locator('button').filter({ has: page.getByText('Math Formula', { exact: true }) });
  await expect(formula).toHaveAttribute('title', /Manim Studio component registry/);
  await formula.click();
  await expect(node(page, 'Math Formula')).toBeVisible();
});

test('uses a compiler diagnostic to propose and apply a local expression repair', async ({ page }) => {
  await page.route('**/api/health', async (route) => {
    const response = await route.fetch();
    await route.fulfill({ response, json: { ...await response.json(), llmConfigured: true } });
  });
  await page.route('**/api/ai/proposals', async (route) => {
    const result = await runPython(repairFixture, route.request().postData() ?? '{}');
    // The fixture writes its JSON after any diagnostics from the Python toolchain.
    await route.fulfill({ json: JSON.parse(result.trimEnd().split(/\r?\n/).at(-1)!) });
  });

  await page.goto('/');
  const example = JSON.parse(readFileSync(resolve('examples/algebra_parabola.json'), 'utf8')) as ProjectDocument;
  const nodes = new Set(['axes', 'parabola', 'show_axes', 'show_curve']);
  const project: ProjectDocument = {
    ...example,
    graph: { ...example.graph, nodes: example.graph.nodes.filter((node) => nodes.has(node.id)),
      edges: example.graph.edges.filter((edge) => nodes.has(edge.source) && nodes.has(edge.target)) },
    timeline: example.timeline.filter((event) => nodes.has(event.nodeId))
      .map((event, index) => ({ ...event, start: index * 0.5, duration: 0.5 })),
    scene: { ...example.scene, pixelWidth: 320, pixelHeight: 180, frameRate: 12 },
  };
  await page.locator('input[type="file"][accept="application/json,.json"]').setInputFiles({
    name: 'parabola-repair.json', mimeType: 'application/json', buffer: Buffer.from(JSON.stringify(project)),
  });
  await page.locator('.react-flow__node[data-id="parabola"]').click();
  const expression = page.getByRole('textbox', { name: /^expression/i });
  await expression.fill('x + unknown');
  await expression.press('Tab');
  await choose(page, 'File', 'Compile Python');
  await page.getByRole('button', { name: 'Repair with AI' }).click();
  // The Ask panel is wider than the blocks. A long message is cut or wrapped then, and does not push the workspace over the properties.
  await expect(page.getByRole('region', { name: 'AI proposal review' }).or(page.getByRole('button', { name: 'Cancel proposal' })).first()).toBeVisible();
  await page.waitForTimeout(500);
  expect(await page.evaluate(() => {
    const right = Math.max(...[...document.querySelectorAll('.centre, .centre > *, .dock-empty *')].map((part) => part.getBoundingClientRect().right));
    return Math.round(right - document.querySelector('.properties-panel')!.getBoundingClientRect().left);
  })).toBeLessThanOrEqual(0);

  const review = page.getByRole('region', { name: 'AI proposal review' });
  await expect(review.getByRole('list', { name: 'Proposed edits' }).getByRole('listitem')).toHaveCount(1, { timeout: 60_000 }); // Python has to start.
  await expect(review.getByText(/Set parameters on parabola/)).toBeVisible();
  await review.getByRole('button', { name: 'View proposed graph' }).click();
  const graphDialog = page.getByRole('dialog', { name: 'Proposed graph' });
  const candidateCurve = graphDialog.locator('.react-flow__node[data-id="parabola"]');
  await expect(candidateCurve).toContainText('modified', { ignoreCase: true });
  await expect(candidateCurve).toContainText('x^2', { useInnerText: true });
  await graphDialog.getByRole('button', { name: 'Original', exact: true }).click();
  await expect(graphDialog.locator('.react-flow__node[data-id="parabola"]')).toContainText('x + unknown');
  await graphDialog.getByRole('button', { name: 'Close', exact: true }).click();
  await review.getByText('Repair sources', { exact: true }).click();
  await expect(review.getByText(/Fixing unsupported function graph expressions/)).toBeVisible();
  await expect(expression).toHaveValue('x + unknown');
  await review.getByRole('button', { name: 'Preview candidate' }).click();
  await expect(review.getByRole('img', { name: 'Manim preview of the proposed scene' })).toBeVisible({ timeout: 90_000 });
  await review.getByRole('button', { name: 'Apply proposal' }).click();
  await page.locator('.react-flow__node[data-id="parabola"]').click();
  await expect(expression).toHaveValue('x^2');
});

test('reviews AI proposals before changing the canvas and rejects stale edits', async ({ page }, testInfo) => {
  await page.route('**/api/health', async (route) => {
    const response = await route.fetch();
    await route.fulfill({ response, json: { ...await response.json(), llmConfigured: true } });
  });
  await page.route('**/api/ai/proposals', async (route) => {
    const result = await runPython(proposalFixture, route.request().postData() ?? '{}');
    await route.fulfill({ json: JSON.parse(result) });
  });

  await page.goto('/');
  await expect(menuButton(page, 'Open')).toBeEnabled();
  await openExample(page, 'Geometry · Circle transformation');
  await expect(node(page, 'Circle')).toBeVisible();
  await openAsk(page);
  await page.getByRole('textbox', { name: 'Describe a change' }).fill('Add a dot at the end');
  const generate = page.getByRole('button', { name: 'Propose the change' });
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

  await choose(page, 'File', 'Save project');
  await expect(page.getByText('Saved', { exact: true })).toBeVisible();
  await openAsk(page);
  await generate.click();
  await review.getByRole('button', { name: 'Apply and save revision' }).click();
  await expect(proposedDot).toBeVisible();
  await page.getByRole('button', { name: 'History', exact: true }).click();
  await expect(page.getByText('Reveal a dot after the circle moves.')).toBeVisible();
  await page.reload();
  await expect(proposedDot).toBeVisible();
});
