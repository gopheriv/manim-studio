import { expect, test } from '@playwright/test';
import { choose, menuButton, openExample } from './catalog-helpers';

// The editor in remote mode (MANIM_STUDIO_RENDER_QUEUE=remote) learns from GET /api/renderer whether the private
// renderer can take work. These tests answer that route in the browser, so they need no renderer and start no render.
const offline = {
  mode: 'remote', configured: true, online: false, available: false, name: 'home-renderer', host: '100.101.102.103:8000',
  detail: 'Cannot reach your renderer "home-renderer" at 100.101.102.103:8000 (timed out). Check that the machine is on, '
    + 'connected to Tailscale, and that the renderer is running. Editing, saving and Fast geometry still work.',
  manimCE: null, sandbox: null, compatible: null,
};

test('an offline renderer is explained while editing, saving and Fast geometry keep working', async ({ page }, testInfo) => {
  const rendering: string[] = [];
  page.on('request', (request) => {
    if (request.method() === 'POST' && /\/api\/(renders|graphs\/preview-frame)$/.test(new URL(request.url()).pathname)) {
      rendering.push(request.url());
    }
  });
  await page.route('**/api/renderer', (route) => route.fulfill({ json: offline }));
  await page.setViewportSize({ width: 1920, height: 1080 });
  await page.goto('/');
  await expect(menuButton(page, 'Open')).toBeEnabled();
  await openExample(page, 'Animation · Overlap motion and style');

  await expect(page.getByRole('status', { name: 'Renderer status' })).toHaveText('Renderer offline');
  const renderButton = page.getByRole('button', { name: 'Render scene' });
  await expect(renderButton).toBeDisabled();
  await expect(renderButton).toHaveAttribute('title', offline.detail);
  await expect(page.getByRole('button', { name: 'Preview frame', exact: true })).toBeDisabled();
  const notice = page.getByRole('status', { name: 'Rendering unavailable' });
  await expect(notice).toContainText('Cannot reach your renderer "home-renderer"');
  await expect(page.getByRole('status', { name: 'Renderer status' })).toHaveAttribute('title', 'home-renderer is offline');
  await page.screenshot({ path: testInfo.outputPath('renderer-offline.png') });

  // Fast geometry is the default; the notice offers it to someone who switched to the Manim preview.
  await page.getByLabel('Preview mode').selectOption('manim');
  await notice.getByRole('button', { name: 'Use Fast geometry' }).click();
  await expect(page.getByLabel('Preview mode')).toHaveValue('approximate');
  await page.getByLabel('Timeline playhead').fill('0.45');
  await expect(page.getByLabel('Approximate geometry at 0.45 seconds', { exact: true })).toBeVisible();

  await page.getByLabel('Project name').fill(`Offline renderer check ${Date.now()}`);
  await choose(page, 'File', 'Save project');
  await expect(page.locator('.save-state')).toHaveText('Saved');
  expect(rendering).toEqual([]);
});

test('the header and Render button follow the renderer when it comes back', async ({ page }) => {
  let status = offline;
  await page.route('**/api/renderer', (route) => route.fulfill({ json: status }));
  await page.setViewportSize({ width: 1920, height: 1080 });
  await page.goto('/');
  await expect(page.getByRole('status', { name: 'Renderer status' })).toHaveText('Renderer offline');
  status = { ...offline, online: true, available: true, detail: null, manimCE: '0.21.0', sandbox: 'container', compatible: true };
  await expect(page.getByRole('status', { name: 'Renderer status' })).toHaveText('Renderer online', { timeout: 20_000 });
  await expect(page.getByRole('button', { name: 'Render scene' })).toBeEnabled();
  await expect(page.getByRole('status', { name: 'Rendering unavailable' })).toHaveCount(0);
  await expect(page.getByRole('status', { name: 'Renderer status' })).toHaveAttribute('title', 'Rendering on home-renderer · ManimCE 0.21.0');
});
