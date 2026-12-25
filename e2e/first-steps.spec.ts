/** What someone meets who has never used Manim: an empty project, everyday words, and formulas as in a notebook. */
import { expect, test } from '@playwright/test';
import { choose, menuButton, node, openAsk, openBlocks, openProject, renderAndReadFrame } from './catalog-helpers';

test('leads from an empty project to a graph on the stage', async ({ page }) => {
  await page.goto('/');
  await expect(menuButton(page, 'File')).toBeEnabled();
  await choose(page, 'File', 'New project');
  const blocks = page.locator('.react-flow__node');
  const step = page.getByRole('region', { name: 'Next step' });
  await expect(blocks).toHaveCount(0);
  await expect(step).toContainText('This scene is empty');

  await step.getByRole('button', { name: 'Add a block' }).click();
  await page.getByLabel('Search blocks').fill('sine wave');
  await page.locator('.tree').getByRole('button', { name: /^Function Graph/ }).click();
  await step.getByRole('button', { name: 'Show Function Graph' }).click();
  // The stage goes to the moment at which the graph is drawn.
  await expect(step).toHaveCount(0);
  await expect(page.getByLabel('Timeline playhead')).toHaveValue('1');

  await node(page, 'Function Graph').click();
  const formula = page.getByLabel('Expression', { exact: true });
  const check = page.getByRole('region', { name: 'Scene check' });
  await formula.fill('1/2x');
  await expect(formula).toHaveAttribute('aria-invalid', 'true');
  await expect(check).toContainText('for example 1/(2x) or (1/2)x');
  await formula.fill('y = 3 sin 2x');
  await expect(formula).not.toHaveAttribute('aria-invalid', 'true');
  await expect(check).toContainText('No problems found');
  await expect(node(page, 'Function Graph')).toContainText('y = 3 sin 2x');

  await formula.blur();
  await page.keyboard.press('Control+a');
  await expect(page.locator('.react-flow__node.selected')).toHaveCount(2);
});

test('adds the block that another one needs, and says where sound and pictures are', async ({ page }) => {
  await page.goto('/');
  await expect(menuButton(page, 'File')).toBeEnabled();
  await choose(page, 'File', 'New project');
  await openBlocks(page);
  const search = page.getByLabel('Search blocks');
  await search.fill('animate number tracker');
  await page.locator('.tree').getByRole('button', { name: /^Animate Number Tracker/ }).click();
  await page.getByRole('region', { name: 'Scene check' }).getByRole('button', { name: 'Add Number Tracker' }).click();
  await expect(node(page, 'Number Tracker')).toHaveCount(1);
  await expect(page.locator('.react-flow__edge')).toHaveCount(1);

  await search.fill('photo');
  await expect(page.getByText('Pictures and video clips cannot be placed in a scene yet.')).toBeVisible();
  await search.fill('music');
  await page.getByRole('button', { name: 'Add it in the Audio tab' }).click();
  await expect(page.locator('.dock-tab', { hasText: 'Audio' })).toHaveAttribute('aria-pressed', 'true');
});

test('makes, saves, reopens and exports a video without any AI provider', async ({ page, request }, testInfo) => {
  const counter = process.env.MANIM_STUDIO_E2E_NO_PROVIDER_URL;
  test.skip(!counter, 'This run uses a provider fixture.');
  test.setTimeout(240_000);
  await page.goto('/');
  await expect(menuButton(page, 'File')).toBeEnabled();
  await choose(page, 'File', 'New project');
  await page.getByLabel('Project name').fill('Without AI');
  await (await openBlocks(page)).fill('circle');
  await page.locator('.tree').getByRole('button', { name: /^Circle/ }).first().click();
  await page.getByRole('region', { name: 'Next step' }).getByRole('button', { name: 'Show Circle' }).click();
  await node(page, 'Circle').click();
  const radius = page.getByRole('spinbutton', { name: /^Radius/ });
  await radius.fill('2.5');
  await radius.press('Tab');

  // What needs a model says so; finding blocks keeps working without one.
  await expect(page.getByRole('button', { name: 'Explain with AI' })).toBeDisabled();
  await expect(page.getByText('Needs a language model')).toBeVisible();
  await openAsk(page);
  await expect(page.getByText('No language model is set up on the API server', { exact: false })).toBeVisible();
  await page.getByLabel('Describe a change').fill('a moving dot');
  await page.getByLabel('Describe a change').press('Enter');
  await expect(page.locator('.talk').getByRole('button', { name: /Dot/ }).first()).toBeVisible();

  const saved = page.waitForResponse((response) => new URL(response.url()).pathname === '/api/projects' && response.request().method() === 'POST');
  await choose(page, 'File', 'Save project');
  const { id } = await (await saved).json() as { id: string };
  await page.reload();
  await expect(menuButton(page, 'File')).toBeEnabled();
  await openProject(page, id);
  await node(page, 'Circle').click();
  await expect(radius).toHaveValue('2.5');

  const frame = await renderAndReadFrame(page, testInfo.outputPath('without-ai.mp4'), 0.9);
  expect(frame.some((value) => value > 100), 'the circle is drawn').toBe(true);
  expect(await (await request.get(`${counter}/calls`)).json(), 'calls to AI providers').toEqual([]);
});
