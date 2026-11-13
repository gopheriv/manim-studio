import { expect, test } from '@playwright/test';
import { renderAndReadFrame } from './catalog-helpers';

test('checks the plotted expression, persists the claim, and blocks a false derivative before rendering', async ({ page }) => {
  await page.goto('/');
  const picker = page.getByLabel('Load example');
  await expect(picker).toBeEnabled();
  await picker.selectOption({ label: 'Algebra · Verify a cubic derivative' });
  const code = page.getByRole('button', { name: 'Code', exact: true });
  await code.click();
  const refresh = page.getByRole('button', { name: 'Refresh code' });
  await refresh.click();
  const report = page.getByRole('region', { name: 'Mathematical verification' });
  await expect(report.getByText('verified', { exact: true })).toBeVisible();
  await report.getByRole('button', { name: 'Inspect input' }).click();
  await expect(page.getByLabel('expression', { exact: true })).toHaveValue('x**3');
  await expect(page.getByLabel('expression', { exact: true })).toBeFocused();

  await report.getByRole('button', { name: 'derivative', exact: true }).click();
  await expect(page.getByLabel('expected', { exact: true })).toHaveValue('3*x**2');
  await expect(page.getByLabel('expected', { exact: true })).toBeFocused();
  await page.getByLabel('expected', { exact: true }).fill('2*x');
  await page.getByRole('button', { name: 'Save project' }).click();
  await expect(page.getByText('Saved', { exact: true })).toBeVisible();
  await page.reload();
  await expect(page.locator('.react-flow__node[data-id="derivative"]')).toBeVisible();

  const renderCalls: string[] = [];
  page.on('request', (request) => {
    if (request.method() === 'POST' && new URL(request.url()).pathname === '/api/renders') renderCalls.push(request.url());
  });
  await page.getByRole('button', { name: 'Render scene' }).click();
  await expect(report.getByText('disproved', { exact: true })).toBeVisible();
  await expect(report).toContainText('x = -1');
  await page.locator('.code-issues').getByRole('button', { name: /Parameters: expected/ }).click();
  await expect(page.getByLabel('expected', { exact: true })).toBeFocused();
  expect(renderCalls).toEqual([]);
});

test('checks a connected matrix inverse with exact fractional entries', async ({ page }) => {
  await page.goto('/');
  const picker = page.getByLabel('Load example');
  await expect(picker).toBeEnabled();
  await picker.selectOption({ label: 'Linear Algebra · Verify a matrix inverse' });
  await page.getByRole('button', { name: 'Code', exact: true }).click();
  await page.getByRole('button', { name: 'Refresh code' }).click();
  const report = page.getByRole('region', { name: 'Mathematical verification' });
  await expect(report.getByText('verified', { exact: true })).toBeVisible();
  await expect(report).toContainText('1/2');
  await report.getByRole('button', { name: 'matrix inverse', exact: true }).click();
  const expected = page.getByRole('textbox', { name: /^expected/ });
  await expected.fill('[["1/3","-1/2"],["0","1"]]');
  await expected.press('Tab');
  await page.getByRole('button', { name: 'Refresh code' }).click();
  await expect(report.getByText('disproved', { exact: true })).toBeVisible();
  await expect(report).toContainText('Row 1, column 1');
});

test('checks a projectile position at physical time before rendering the scene', async ({ page }, testInfo) => {
  await page.goto('/');
  const picker = page.getByLabel('Load example');
  await expect(picker).toBeEnabled();
  await picker.selectOption({ label: 'Physics · Verify a projectile position' });
  await page.getByRole('button', { name: 'Code', exact: true }).click();
  const refresh = page.getByRole('button', { name: 'Refresh code' });
  await refresh.click();
  const report = page.getByRole('region', { name: 'Mathematical verification' });
  await expect(report.getByText('verified', { exact: true })).toBeVisible();
  await expect(report.getByText('Numerical check', { exact: true })).toBeVisible();
  await expect(report).toContainText('m at 0.5 s');
  await report.getByRole('button', { name: 'path position', exact: true }).click();
  const expected = page.getByRole('textbox', { name: 'expected', exact: true });
  await expect(expected).toBeFocused();
  await expected.fill('[0,0]');
  await expected.press('Tab');
  const renders: string[] = [];
  page.on('request', (request) => {
    if (request.method() === 'POST' && new URL(request.url()).pathname === '/api/renders') renders.push(request.url());
  });
  await page.getByRole('button', { name: 'Render scene' }).click();
  await expect(report.getByText('disproved', { exact: true })).toBeVisible();
  await expect(report).toContainText('Position error');
  expect(renders).toHaveLength(0);

  await expected.fill('[1.434,0.822]');
  await expected.press('Tab');
  await refresh.click();
  await expect(report.getByText('verified', { exact: true })).toBeVisible();
  // 0.5 physical seconds is about 60% of the flight, which starts at 1.4s and plays for 2.5s.
  const frame = await renderAndReadFrame(page, testInfo.outputPath('verified-projectile.mp4'), 2.9);
  let orangePixels = 0;
  for (let y = 67; y <= 77; y += 1) {
    for (let x = 186; x <= 198; x += 1) {
      const offset = (y * 320 + x) * 3;
      const [red, green, blue] = frame.subarray(offset, offset + 3);
      if (red > 170 && red > green + 24 && green > blue + 20) orangePixels += 1;
    }
  }
  expect(orangePixels).toBeGreaterThan(4);
  expect(renders).toHaveLength(1);
});

test('checks a drawn tangent against the actual function and axes before exporting', async ({ page }, testInfo) => {
  await page.goto('/');
  const picker = page.getByLabel('Load example');
  await expect(picker).toBeEnabled();
  await picker.selectOption({ label: 'Calculus · Verify a tangent line' });
  await page.getByRole('button', { name: 'Code', exact: true }).click();
  const refresh = page.getByRole('button', { name: 'Refresh code' });
  await refresh.click();
  const report = page.getByRole('region', { name: 'Mathematical verification' });
  await expect(report.getByText('verified', { exact: true })).toBeVisible({ timeout: 50_000 });
  await report.getByRole('button', { name: 'tangent alignment' }).click();
  await expect(page.getByRole('spinbutton', { name: 'at x', exact: true })).toBeFocused();
  const line = page.locator('.react-flow__node[data-id="tangent"]');
  await line.focus();
  await line.press('Enter');
  const end = page.getByRole('textbox', { name: 'end', exact: true });
  await end.fill('[1.5,3]');
  await end.press('Tab');
  const renders: string[] = [];
  page.on('request', (request) => {
    if (request.method() === 'POST' && new URL(request.url()).pathname === '/api/renders') renders.push(request.url());
  });
  await page.getByRole('button', { name: 'Render scene' }).click();
  await expect(report.getByText('disproved', { exact: true })).toBeVisible({ timeout: 50_000 });
  await expect(report).toContainText('line direction differs');
  expect(renders).toHaveLength(0);
  await end.fill('[1.5,2]');
  await end.press('Tab');
  await refresh.click();
  await expect(report.getByText('verified', { exact: true })).toBeVisible({ timeout: 50_000 });
  const frame = await renderAndReadFrame(page, testInfo.outputPath('verified-tangent.mp4'), 2.25);
  let gold = 0;
  let teal = 0;
  for (let i = 0; i < frame.length; i += 3) {
    const [r, g, b] = frame.subarray(i, i + 3);
    if (r > 150 && r > g + 15 && g > b + 40) gold++;
    if (g > 120 && g > r + 40 && b > r + 30) teal++;
  }
  expect(gold).toBeGreaterThan(20);
  expect(teal).toBeGreaterThan(20);
  expect(renders).toHaveLength(1);
});
