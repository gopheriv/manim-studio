import { expect, test, type Locator, type Page } from '@playwright/test';
import { addBlock, blockItem, browseBlocks, choose, connect, fitGraph, node, openProject } from './catalog-helpers';
import { stressScene } from './fixtures/stress-scene';

test.use({ viewport: { width: 1600, height: 1000 } });

const spin = (page: Page, name: string) => page.getByRole('spinbutton', { name, exact: true });

/** Paste text into a field the way a browser does, so the editor's paste handling runs. */
async function paste(target: Locator, text: string) {
  await target.focus();
  await target.evaluate((element, value) => {
    const data = new DataTransfer();
    data.setData('text/plain', value);
    element.dispatchEvent(new ClipboardEvent('paste', { clipboardData: data, bubbles: true, cancelable: true }));
  }, text);
}

test('edits points, lists and tables with typed controls instead of JSON', async ({ page }) => {
  await page.goto('/');

  // Points: a polygon's vertices are rows of x and y.
  await addBlock(page, 'polygon', 'Polygon', { in: ['Geometry'] });
  await node(page, 'Polygon').click();
  const vertices = page.getByRole('group', { name: 'Vertices' });
  await expect(vertices.getByText('3 of 3–20 points')).toBeVisible();
  await expect(spin(page, 'Vertices 3 y')).toHaveValue('1');
  await vertices.getByRole('button', { name: 'Add point' }).click();
  await expect(vertices.getByText('4 of 3–20 points')).toBeVisible();
  await spin(page, 'Vertices 4 x').fill('-2');
  await spin(page, 'Vertices 4 y').fill('0.5');
  await vertices.getByRole('button', { name: 'Move Vertices 4 up' }).click();
  await expect(spin(page, 'Vertices 3 x')).toHaveValue('-2');
  // The minimum of three points is enforced by disabling removal, not by an error after the fact.
  await vertices.getByRole('button', { name: 'Remove Vertices 4' }).click();
  await expect(vertices.getByRole('button', { name: 'Remove Vertices 1' })).toBeDisabled();
  await expect(page.getByText('Corners in order, in scene coordinates.')).toBeVisible();

  // Bulk editing stays available as JSON.
  await page.getByRole('button', { name: 'Edit Vertices as JSON' }).click();
  const json = page.getByRole('textbox', { name: 'Vertices', exact: true });
  await expect(json).toHaveValue('[[-1,-1],[1,-1],[-2,0.5]]');
  await json.fill('[[0,0],[2,0],[2,2],[0,2]]');
  await json.press('Tab');
  await page.getByRole('button', { name: 'Edit Vertices as JSON' }).click();
  await expect(spin(page, 'Vertices 4 y')).toHaveValue('2');
  // F36: unreadable text and a wrong shape are refused with a reason, and the last valid value stays.
  await page.getByRole('button', { name: 'Edit Vertices as JSON' }).click();
  await json.fill('oops');
  await json.press('Tab');
  await expect(page.getByRole('alert').filter({ hasText: 'Enter valid JSON.' })).toBeVisible();
  await json.fill('[[0,0],[1,1]]');
  await json.press('Tab');
  await expect(json).toHaveAttribute('aria-invalid', 'true');
  await expect(page.getByRole('alert').filter({ hasText: 'Enter valid JSON.' })).toHaveCount(0);
  await page.getByRole('button', { name: 'Edit Vertices as JSON' }).click();
  await expect(spin(page, 'Vertices 4 y')).toHaveValue('2');

  // Lists: paste a column of samples from a spreadsheet.
  await addBlock(page, 'histogram', 'Histogram', { in: ['Statistics & Data'] });
  await node(page, 'Histogram').click();
  const samples = page.getByRole('group', { name: 'Samples' });
  await paste(spin(page, 'Samples 1'), '0.5\n1.5\n1.5\n2.5\n3.5');
  await expect(samples.getByText(/^5 of \d+–\d+ values$/)).toBeVisible();
  await expect(spin(page, 'Samples 5')).toHaveValue('3.5');
  await paste(spin(page, 'Samples 1'), '1, two, 3');
  await expect(samples.getByRole('alert')).toHaveText('Paste numbers separated by commas, spaces or new lines.');
  await expect(spin(page, 'Samples 5')).toHaveValue('3.5');

  // Tables: resize a matrix and paste rows.
  await addBlock(page, 'matrix', 'Matrix', { in: ['Algebra'] });
  await node(page, 'Matrix').click();
  const entries = page.getByRole('group', { name: 'Entries' });
  await expect(entries.getByText('2 × 2')).toBeVisible();
  await entries.getByRole('button', { name: 'Row', exact: true }).click();
  await entries.getByRole('button', { name: 'Column', exact: true }).click();
  await expect(entries.getByText('3 × 3')).toBeVisible();
  await spin(page, 'Entries row 3 column 3').fill('9');
  await entries.getByRole('button', { name: 'Remove Entries column 2' }).click();
  await expect(entries.getByText('3 × 2')).toBeVisible();
  await expect(spin(page, 'Entries row 3 column 2')).toHaveValue('9');
  await paste(spin(page, 'Entries row 1 column 1'), '1\t0\n0\t1');
  await expect(entries.getByText('2 × 2')).toBeVisible();
  await expect(spin(page, 'Entries row 2 column 2')).toHaveValue('1');

  // The values survive a save and reload.
  await choose(page, 'File', 'Save project');
  await expect(page.getByText('Saved', { exact: true })).toBeVisible();
  await page.reload();
  await node(page, 'Polygon').click();
  await expect(spin(page, 'Vertices 3 x')).toHaveValue('2');
  await node(page, 'Histogram').click();
  await expect(spin(page, 'Samples 2')).toHaveValue('1.5');
});

test('shows units, help, conditions and reset, and undoes typing in one step', async ({ page }) => {
  await page.goto('/');

  // Angles say their unit and show the other one beside the field.
  await addBlock(page, 'arc', 'Arc', { in: ['Geometry'] });
  await node(page, 'Arc').click();
  const sweep = page.locator('[data-parameter="angle"]');
  await expect(sweep.getByText('rad', { exact: true })).toBeVisible();
  await expect(sweep.getByText('= 90°')).toBeVisible();
  await spin(page, 'Sweep').fill('3.1416');
  await expect(sweep.getByText('= 180°')).toBeVisible();

  // Typing a value is one undo step, and Reset returns to the block's default.
  const radius = spin(page, 'Radius');
  await expect(radius).toHaveValue('1.5');
  await radius.fill('');
  await radius.pressSequentially('2.75', { delay: 40 });
  await page.getByRole('button', { name: 'Undo', exact: true }).click();
  await expect(radius).toHaveValue('1.5');
  await page.getByRole('button', { name: 'Redo', exact: true }).click();
  await expect(radius).toHaveValue('2.75');
  await page.getByRole('button', { name: 'Reset Radius to default' }).click();
  await expect(radius).toHaveValue('1.5');
  await expect(page.getByRole('button', { name: 'Reset Radius to default' })).toHaveCount(0);

  // Help is off by default and can be shown; the choice is remembered.
  const help = page.getByText('Distance from the center to the edge. Range: 0.05 to 8.');
  // Hidden help stays in the page for screen readers, so check how it is shown rather than whether it exists.
  await expect(help).toHaveClass('visually-hidden');
  await page.getByLabel('Show help').check();
  await expect(help).toHaveClass('parameter-help');
  await page.reload();
  await addBlock(page, 'verify expression', 'Verify Expression', { in: ['Control'] });
  await node(page, 'Verify Expression').click();
  await expect(page.getByLabel('Show help')).toBeChecked();

  // Parameters that only apply to a limit appear when the check is a limit.
  await expect(spin(page, 'Limit point')).toHaveCount(0);
  await expect(page.getByLabel('Interval', { exact: true })).toHaveCount(0);
  await page.getByLabel('Check', { exact: true }).selectOption({ label: 'Its limit is the expected value' });
  await expect(spin(page, 'Limit point')).toBeVisible();
  await expect(page.getByLabel('Approach from', { exact: true })).toHaveValue('both');
  await page.getByLabel('Restrict to interval', { exact: true }).check();
  await expect(spin(page, 'Interval From')).toHaveValue('-1');
  await expect(spin(page, 'Interval To')).toHaveValue('1');
});

test('node cards and the library tell blocks apart and flag what is missing', async ({ page }) => {
  await page.goto('/');

  // Blocks are listed under their category, which shows its colour.
  const geometry = await browseBlocks(page, 'Geometry');
  await expect(geometry.locator(blockItem(page, 'Circle'))).toBeVisible();
  await expect(geometry.locator(blockItem(page, 'Square'))).toBeVisible();
  await expect(page.locator('.tree').getByRole('button', { name: /^Geometry/ }).locator('.accent-geometry')).toBeVisible();

  // Node card: a category with "&" in its name still gets its colour.
  await addBlock(page, 'cumulative frequency', 'Grouped Cumulative Frequency', { in: ['Statistics & Data'] });
  const card = node(page, 'Grouped Cumulative Frequency');
  await expect(card.locator('.studio-node')).toHaveClass(/accent-statistics/);

  // A required input that is not connected is named on the card and marked at its port.
  await expect(card.locator('.is-missing')).toHaveText(/ missing$/);
  await expect(card.locator('.react-flow__handle.port-missing')).toHaveCount(1);

  // Problems from the last compile are counted on the block, and cleared when the scene changes.
  await choose(page, 'File', 'Compile Python');
  await expect(card.getByRole('img', { name: /^\d+ problems?$/ })).toBeVisible();
  await card.click();
  await spin(page, 'Bins').fill('5');
  await expect(card.getByRole('img', { name: /^\d+ problems?$/ })).toHaveCount(0);

  // Once it is connected, the card shows its chosen values instead.
  await addBlock(page, 'axes', 'Axes', { in: ['Geometry'] });
  await fitGraph(page);
  await connect(page, node(page, 'Axes').locator('.react-flow__handle.source').first(), card.locator('.react-flow__handle.port-missing'));
  await expect(card.locator('.is-missing')).toHaveCount(0);
  await expect(card.locator('.node-param').filter({ hasText: 'Samples' })).toContainText('7 values');
  await expect(card.locator('.node-param').filter({ hasText: 'Bins' })).toContainText('5');
});

/** A point on the canvas with no block, control or minimap under it. */
async function emptyCanvasPoint(page: Page) {
  const point = await page.evaluate(() => {
    const pane = document.querySelector('.react-flow__pane');
    if (!pane) return null;
    const bounds = pane.getBoundingClientRect();
    for (let y = bounds.top + 40; y < bounds.bottom - 60; y += 20) {
      for (let x = bounds.left + 90; x < bounds.right - 60; x += 20) {
        const clear = [[0, 0], [-30, 0], [30, 0], [0, -30], [0, 30], [-30, -30], [30, 30], [-30, 30], [30, -30]].every(([dx, dy]) =>
          document.elementFromPoint(x + dx, y + dy)?.classList.contains('react-flow__pane'));
        if (clear) return { x, y };
      }
    }
    return null;
  });
  if (!point) throw new Error('The canvas has no empty area to drop on');
  return point;
}

test('wires blocks faster: Show with, compatible ports and drop to add', async ({ page }) => {
  await page.goto('/');
  await addBlock(page, 'star', 'Star', { in: ['Geometry'] });
  await addBlock(page, 'indicate', 'Pulse', { in: ['Animation'] });
  await addBlock(page, 'sequence', 'Sequence', { in: ['Control'] });
  await fitGraph(page);
  const star = node(page, 'Star');
  const indicate = node(page, 'Pulse');
  const creates = node(page, 'Create');
  const createCount = await creates.count();
  const fadeCount = await node(page, 'Fade In').count();
  const fadeEvents = await page.getByLabel('Fade In duration').count();
  const edgeCount = await page.locator('.react-flow__edge').count();

  // Show with: one click adds the animation, wires it and schedules it; one undo removes all three.
  await star.click();
  const showWith = page.getByRole('group', { name: 'Show this block' });
  await expect(showWith).toContainText('Not on the timeline');
  await showWith.getByRole('button', { name: 'Create', exact: true }).click();
  await expect(creates).toHaveCount(createCount + 1);
  await expect(page.locator('.react-flow__edge')).toHaveCount(edgeCount + 1);
  await expect(showWith).toHaveCount(0);
  await expect(page.getByRole('spinbutton', { name: 'Outer radius', exact: true })).toBeVisible();
  await page.getByRole('button', { name: 'Undo', exact: true }).click();
  await expect(creates).toHaveCount(createCount);
  await expect(page.locator('.react-flow__edge')).toHaveCount(edgeCount);
  await expect(showWith).toBeVisible();

  // A wire released on a port that cannot take it is a failed connection: no menu, and the next wire still works.
  const output = star.locator('.react-flow__handle.source').first();
  const menu = page.getByRole('dialog', { name: 'Connect Object to a new block' });
  await connect(page, output, node(page, 'Sequence').locator('.react-flow__handle.target[data-handleid="steps"]'));
  await expect(page.locator('.react-flow__edge')).toHaveCount(edgeCount);
  await expect(menu).toHaveCount(0);
  await connect(page, output, indicate.locator('.react-flow__handle.target[data-handleid="object"]'));
  await expect(page.locator('.react-flow__edge')).toHaveCount(edgeCount + 1);
  await page.getByRole('button', { name: 'Undo', exact: true }).click();
  await expect(page.locator('.react-flow__edge')).toHaveCount(edgeCount);

  // While a wire is dragged, ports that can take it are highlighted and the others are dimmed.
  await fitGraph(page);
  const from = await output.boundingBox();
  if (!from) throw new Error('The Star output must be visible');
  const drop = await emptyCanvasPoint(page);
  await page.mouse.move(from.x + from.width / 2, from.y + from.height / 2);
  await page.mouse.down();
  await page.mouse.move(drop.x, drop.y, { steps: 12 });
  await expect(indicate.locator('.react-flow__handle.target[data-handleid="object"]')).toHaveClass(/port-compatible/);
  await expect(indicate.locator('.react-flow__handle.source')).toHaveClass(/port-dimmed/);

  // Released over empty canvas, the wire offers blocks that can take it; the pick is added there, connected.
  await page.mouse.up();
  await expect(menu.getByRole('option').first()).toHaveText(/^Create/);
  await expect(indicate.locator('.react-flow__handle.source')).not.toHaveClass(/port-dimmed/);
  await menu.getByRole('searchbox', { name: 'Filter blocks' }).fill('fade in');
  await expect(menu.getByRole('option')).toHaveCount(1);
  await page.keyboard.press('Enter');
  await expect(menu).toHaveCount(0);
  await expect(node(page, 'Fade In')).toHaveCount(fadeCount + 1);
  await expect(page.locator('.react-flow__edge')).toHaveCount(edgeCount + 1);
  // The new animation is also on the timeline.
  await expect(page.getByLabel('Fade In duration')).toHaveCount(fadeEvents + 1);

  // Escape closes the menu without adding anything.
  await star.click();
  await fitGraph(page);
  const again = await output.boundingBox();
  const second = await emptyCanvasPoint(page);
  if (!again) throw new Error('The Star output must be visible');
  await page.mouse.move(again.x + again.width / 2, again.y + again.height / 2);
  await page.mouse.down();
  await page.mouse.move(second.x, second.y, { steps: 12 });
  await page.mouse.up();
  await expect(menu).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(menu).toHaveCount(0);
  await expect(page.locator('.react-flow__edge')).toHaveCount(edgeCount + 1);
});

test('N goes from problem to problem in a large scene, chapter by chapter', async ({ page }) => {
  // Sixty blocks in two chapters. Each chapter has one unfinished block; a third unfinished one is muted, so it is no problem.
  const { graph, timeline, scene } = stressScene(60);
  const loose = (id: string, x: number, bypass?: string) => ({ id, componentId: 'animation.create', parameters: {}, position: { x, y: 900 }, ...(bypass ? { bypass } : {}) });
  const document = { graph: { ...graph, nodes: [...graph.nodes, loose('late', 1600), loose('early', 0), loose('muted', 800, 'mute')] }, scene,
    timeline: [...timeline, ...['late', 'early', 'muted'].map((id) => ({ id: `at-${id}`, nodeId: id, start: 1, duration: 1 }))],
    chapters: [{ id: 'one', name: 'Opening', color: '#58a6ff', nodeIds: ['point', 'early'] }, { id: 'two', name: 'Ending', color: '#f0883e', nodeIds: ['shape-3', 'late'] }] };
  const made = await page.request.post('/api/projects', { data: { name: `Problems ${Date.now().toString(36)}`, ...document } });
  expect(made.status(), await made.text()).toBe(201);
  await page.goto('/');
  await openProject(page, (await made.json()).id);
  const check = page.getByRole('region', { name: 'Scene check' });
  const chosen = page.locator('.react-flow__node.selected');
  await expect(check).toContainText('1/');
  await expect(check).toContainText('Opening');
  await page.keyboard.press('n');
  await expect(chosen).toHaveAttribute('data-id', 'early');
  await page.keyboard.press('n');
  await expect(check).toContainText('Ending');
  await expect(chosen).toHaveAttribute('data-id', 'late');
  await expect(chosen).toBeInViewport();
  await page.keyboard.press('Shift+N');
  await expect(check).toContainText('Opening');
  await expect(chosen).toHaveAttribute('data-id', 'early');
  await expect(chosen).toBeInViewport();
  // Going there is no edit, so opening the project was not stopped by it.
  await expect(page.locator('.status')).not.toContainText('Could not open');
});
