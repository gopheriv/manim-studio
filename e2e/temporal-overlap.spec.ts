import { expect, test } from '@playwright/test';
import { randomUUID } from 'node:crypto';
import { previewTimelineEnd, readVideoFrame, renderAndReadFrame } from './catalog-helpers';

function pixelsNear(frame: Buffer, x: number, y: number, predicate: (r: number, g: number, b: number) => boolean) {
  let hits = 0;
  for (let row = y - 4; row <= y + 4; row++) {
    for (let column = x - 4; column <= x + 4; column++) {
      const at = (row * 320 + column) * 3;
      if (predicate(frame[at], frame[at + 1], frame[at + 2])) hits++;
    }
  }
  return hits;
}

test('opens the two conflicting timeline events and focuses the later start control', async ({ page }) => {
  const now = new Date().toISOString();
  const document = {
    schemaVersion: '1.0.0', id: randomUUID(), name: 'Overlapping shifts', createdAt: now, updatedAt: now,
    graph: {
      schemaVersion: '1.0.0',
      nodes: [
        { id: 'dot', componentId: 'geometry.dot', position: { x: 80, y: 80 } },
        { id: 'first', componentId: 'animation.shift', position: { x: 380, y: 80 } },
        { id: 'second', componentId: 'animation.shift', position: { x: 380, y: 220 } },
      ],
      edges: ['first', 'second'].map((target) => ({ id: `wire-${target}`, source: 'dot', target })),
    },
    timeline: [
      { id: 'first-shift', nodeId: 'first', start: 0, duration: 1 },
      { id: 'second-shift', nodeId: 'second', start: 0.5, duration: 1 },
    ],
    scene: { frameWidth: 14.222, frameHeight: 8, frameRate: 24 },
  };
  await page.goto('/');
  await expect(page.getByLabel('Load example')).toBeEnabled();
  await page.locator('input[type="file"][accept="application/json,.json"]').setInputFiles({
    name: 'overlapping-shifts.json', mimeType: 'application/json', buffer: Buffer.from(JSON.stringify(document)),
  });
  await expect(page.getByLabel('Project name')).toHaveValue(document.name);
  await page.getByRole('button', { name: 'Code', exact: true }).click();
  const compile = page.getByRole('button', { name: 'Refresh code' });
  await compile.click();
  await page.getByRole('button', { name: /These events overlap on dot.position/ }).click();
  const starts = page.getByRole('spinbutton', { name: 'Shift start', exact: true });
  await expect(starts.nth(1)).toBeFocused();
  await expect(starts.nth(1)).toHaveAccessibleDescription(/overlap on dot.position.*0.5–1s/);
  await expect(page.getByLabel('Timeline playhead')).toHaveValue('0.5');
  await expect(page.locator('.timeline-row.row-diagnostic')).toHaveCount(2);
  await starts.nth(1).fill('1');
  await expect(page.locator('.timeline-row.row-diagnostic')).toHaveCount(0);
  await page.getByRole('button', { name: 'Code', exact: true }).click();
  await compile.click();
  await expect(page.getByText('Graph validated and compiled to ManimCE Python.')).toBeVisible();
});

test('focuses invalid fields and brings both ends of a mistyped wire into view', async ({ page }) => {
  const now = new Date().toISOString();
  const document = {
    schemaVersion: '1.0.0', id: randomUUID(), name: 'Invalid circle graph', createdAt: now, updatedAt: now,
    graph: {
      schemaVersion: '1.0.0',
      nodes: [
        { id: 'circle', componentId: 'geometry.circle', position: { x: 80, y: 80 }, parameters: { radius: -1 } },
        { id: 'draw', componentId: 'animation.create', position: { x: 1400, y: 80 } },
        { id: 'other-draw', componentId: 'animation.create', position: { x: 2600, y: 380 } },
        { id: 'axes', componentId: 'geometry.axes', position: { x: 80, y: 240 }, parameters: { x_min: 0, x_max: 0 } },
      ],
      edges: [
        { id: 'valid-wire', source: 'circle', target: 'draw' },
        { id: 'invalid-wire', source: 'draw', sourceHandle: 'animation', target: 'other-draw' },
      ],
    },
    timeline: [
      { id: 'first-draw', nodeId: 'draw', start: 0, duration: 1 },
      { id: 'second-draw', nodeId: 'other-draw', start: 1, duration: 1 },
    ],
    scene: { frameWidth: 14.222, frameHeight: 8, frameRate: 24 },
  };
  await page.goto('/');
  await expect(page.getByLabel('Load example')).toBeEnabled();
  await page.locator('input[type="file"][accept="application/json,.json"]').setInputFiles({
    name: 'invalid-circle.json', mimeType: 'application/json', buffer: Buffer.from(JSON.stringify(document)),
  });
  await expect(page.getByLabel('Project name')).toHaveValue(document.name);
  await page.getByRole('button', { name: 'Code', exact: true }).click();
  await page.getByRole('button', { name: 'Refresh code' }).click();
  await page.getByRole('button', { name: /radius.*at least/ }).click();
  const radius = page.getByRole('spinbutton', { name: 'Radius', exact: true });
  await expect(radius).toBeFocused();
  await expect(radius).toHaveAttribute('aria-invalid', 'true');
  await page.getByRole('button', { name: /'x_min' must be smaller than 'x_max'/ }).click();
  await expect(page.getByRole('spinbutton', { name: 'x minimum', exact: true })).toBeFocused();
  await expect(page.getByRole('spinbutton', { name: 'x maximum', exact: true })).toHaveAttribute('aria-invalid', 'true');
  await page.getByRole('button', { name: /Cannot connect animation to mobject/i }).click();
  const wire = page.locator('.react-flow__edge[data-id="invalid-wire"]');
  await expect(wire).toHaveClass(/\bselected\b/);
  await expect(wire).toBeFocused();
  await expect(page.locator('.react-flow__node[data-id="draw"]')).toBeInViewport();
  await expect(page.locator('.react-flow__node[data-id="other-draw"]')).toBeInViewport();
});

test('exports a moving, recolored dot and a marker that appears on its own schedule', async ({ page }, testInfo) => {
  await page.goto('/');
  const picker = page.getByLabel('Load example');
  await expect(picker).toBeEnabled();
  await picker.selectOption({ label: 'Animation · Overlap motion and style' });
  const styleStart = page.getByLabel('Animate Style start', { exact: true });
  await expect(styleStart).toHaveValue('0.7');
  await styleStart.fill('0.6');
  await page.getByRole('button', { name: 'Save project' }).click();
  await expect(page.getByText('Saved', { exact: true })).toBeVisible();
  await page.reload();
  await expect(styleStart).toHaveValue('0.6');
  await previewTimelineEnd(page, 3);
  await page.screenshot({ path: testInfo.outputPath('overlap-preview.png') });

  const file = testInfo.outputPath('overlapping-motion-and-style.mp4');
  const late = await renderAndReadFrame(page, file, 2.8);
  const early = readVideoFrame(file, 0.45, 320, 180);
  const during = readVideoFrame(file, 1.65, 320, 180);
  const green = (r: number, g: number, b: number) => g > r + 35 && g > b + 28;
  expect(pixelsNear(early, 123, 90, (r, _g, b) => b > r + 80)).toBeGreaterThan(18);
  expect(pixelsNear(early, 115, 128, green)).toBe(0);
  expect(pixelsNear(during, 204, 90, (r, g, b) => r > 120 && g > 110 && r > b - 10)).toBeGreaterThan(18);
  expect(pixelsNear(during, 115, 128, green)).toBeGreaterThan(9);
  expect(pixelsNear(late, 228, 90, (r, _g, b) => r > b + 60 && r > 150)).toBeGreaterThan(18);
});

test('navigates from a real Manim traceback to the block and its generated Python', async ({ page }) => {
  await page.goto('/');
  const picker = page.getByLabel('Load example');
  await expect(picker).toBeEnabled();
  await picker.selectOption({ label: 'Algebra · Shift a parabola' });
  const curve = page.locator('.react-flow__node[data-id="parabola"]');
  await curve.click();
  const expression = page.getByRole('textbox', { name: /^expression/i });
  await expect(expression).toHaveValue('x**2');
  await expression.fill('1/0');
  await expression.press('Tab');
  await page.getByRole('button', { name: 'Clear selection' }).click();
  await page.getByRole('button', { name: 'Render scene' }).click();

  const diagnostic = page.getByRole('button', { name: /Manim reported ZeroDivisionError at generated line/ });
  await expect(diagnostic).toContainText('expression', { timeout: 150_000 });
  const line = (await diagnostic.innerText()).match(/generated line (\d+)/)?.[1];
  expect(line).toBeDefined();
  await diagnostic.click();
  await expect(curve).toHaveClass(/\bselected\b/);
  await expect(expression).toHaveValue('1/0');
  await expect(expression).toBeFocused();

  await page.getByRole('button', { name: 'Code', exact: true }).click();
  await page.getByRole('button', { name: 'Refresh code' }).click();
  await expect(page.getByText(`Selected block · line ${line}`)).toBeVisible();
  await expect(page.getByRole('region', { name: 'Generated ManimCE Python source' }).locator('[aria-current="location"] code').filter({ hasText: /lambda\s*x.*1\s*\/\s*0/ })).toBeVisible();
});

test('selects the responsible block from an actual native preview failure', async ({ page }) => {
  await page.goto('/');
  const picker = page.getByLabel('Load example');
  await expect(picker).toBeEnabled();
  await picker.selectOption({ label: 'Algebra · Shift a parabola' });
  const curve = page.locator('.react-flow__node[data-id="parabola"]');
  await curve.click();
  const expression = page.getByRole('textbox', { name: /^expression/i });
  await expression.fill('1/0');
  await expression.press('Tab');
  await page.getByRole('button', { name: 'Clear selection' }).click();
  await page.getByRole('button', { name: 'Preview frame', exact: true }).click();
  const diagnostic = page.getByRole('button', { name: /Manim reported ZeroDivisionError at generated line/ });
  await expect(diagnostic).toBeVisible({ timeout: 90_000 });
  await diagnostic.click();
  await expect(curve).toHaveClass(/\bselected\b/);
  await expect(expression).toHaveValue('1/0');
  await expect(expression).toBeFocused();
});
