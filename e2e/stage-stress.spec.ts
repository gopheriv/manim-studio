import { expect, test, type Page, type TestInfo } from '@playwright/test';
import { menuItems, openProject } from './catalog-helpers';
import { clickTrack, stressScene } from './fixtures/stress-scene';

type Evaluation = { path: string; sent: number; bytes: number; done: number | null; received: number; aborted: boolean };
type Sound = { when: number; offset: number; rate: number; context: AudioContext; stopped: boolean };
declare global {
  interface Window { __evaluations: Evaluation[]; __draws: number[]; __sounds: Sound[] }
}

/** Counts what the stage asks the server for, when it draws, and which sounds are started. Nothing is answered here. */
async function watch(page: Page) {
  await page.addInitScript(() => {
    window.__evaluations = [];
    window.__draws = [];
    window.__sounds = [];
    const send = window.fetch;
    window.fetch = async (input, init) => {
      const path = new URL(typeof input === 'string' ? input : input instanceof URL ? input.href : input.url, location.href).pathname;
      if (!path.startsWith('/api/graphs/evaluate')) return send(input, init);
      const entry: Evaluation = { path, sent: performance.now(), bytes: new Blob([String(init?.body ?? '')]).size, done: null, received: 0, aborted: false };
      window.__evaluations.push(entry);
      const lost = (error: unknown) => { entry.aborted = true; throw error; };
      const response = await send(input, init).catch(lost);
      void response.clone().arrayBuffer().then((data) => { entry.done = performance.now(); entry.received = data.byteLength; }, () => { entry.aborted = true; });
      return response;
    };
    // Chrome may draw on the graphics card or on the processor, which smooth edges differently. Pictures are compared here.
    const context = HTMLCanvasElement.prototype.getContext as (this: HTMLCanvasElement, kind: string, options?: object) => RenderingContext | null;
    HTMLCanvasElement.prototype.getContext = function (this: HTMLCanvasElement, kind: string, options?: object) {
      return context.call(this, kind, kind === '2d' ? { ...options, willReadFrequently: true } : options);
    } as typeof HTMLCanvasElement.prototype.getContext;
    // The stage sets the transform once at the start of each picture.
    const transform = CanvasRenderingContext2D.prototype.setTransform;
    CanvasRenderingContext2D.prototype.setTransform = function (this: CanvasRenderingContext2D, ...values: unknown[]) {
      if (this.canvas.getAttribute('aria-label')?.startsWith('Approximate geometry')) window.__draws.push(performance.now());
      return (transform as (...items: unknown[]) => void).apply(this, values);
    } as typeof transform;
    const [start, stop] = [AudioBufferSourceNode.prototype.start, AudioBufferSourceNode.prototype.stop];
    const sounds = new WeakMap<AudioBufferSourceNode, Sound>();
    AudioBufferSourceNode.prototype.start = function (when = 0, offset = 0, length?: number) {
      const sound = { when: Math.max(when, this.context.currentTime), offset, rate: this.playbackRate.value, context: this.context as AudioContext, stopped: false };
      sounds.set(this, sound);
      window.__sounds.push(sound);
      this.addEventListener('ended', () => { sound.stopped = true; });
      return length === undefined ? start.call(this, when, offset) : start.call(this, when, offset, length);
    };
    AudioBufferSourceNode.prototype.stop = function (when) {
      const sound = sounds.get(this);
      if (sound) sound.stopped = true;
      return stop.call(this, when);
    };
  });
}

async function openScene(page: Page, name: string, document: object) {
  const created = await page.request.post('/api/projects', { data: { name, ...document } });
  expect(created.status(), await created.text()).toBe(201);
  return await created.json() as { id: string } & Record<string, unknown>;
}

const picture = (page: Page) => page.locator('canvas[aria-label^="Approximate geometry"]').evaluate(async (canvas: HTMLCanvasElement) => {
  const { data } = canvas.getContext('2d')!.getImageData(0, 0, canvas.width, canvas.height);
  return [...new Uint8Array(await crypto.subtle.digest('SHA-256', data))].map((byte) => byte.toString(16).padStart(2, '0')).join('');
});
const percentile = (values: number[], part: number) => [...values].sort((left, right) => left - right)[Math.min(values.length - 1, Math.ceil(values.length * part) - 1)];
const rounded = (value: number) => Math.round(value * 10) / 10;

async function keep(testInfo: TestInfo, name: string, numbers: object) {
  console.log(`${name} ${JSON.stringify(numbers)}`);
  await testInfo.attach(name, { body: JSON.stringify(numbers, null, 2), contentType: 'application/json' });
}

// The limits leave room for a busy computer; the measured numbers are attached to the report.
for (const [blocks, limit] of [[30, 1000], [100, 1500]] as const) {
  test(`a scene of ${blocks} blocks follows a dragged value, and undo and Escape bring back exactly what was there`, async ({ page }, testInfo) => {
    await watch(page);
    const project = await openScene(page, `Stress ${blocks} ${Date.now().toString(36)}`, stressScene(blocks));
    await page.goto('/');
    await openProject(page, project.id);
    await expect.poll(async () => page.locator('.status').innerText()).toContain(`${blocks} blocks`);
    await page.getByLabel('Preview mode').selectOption('approximate');
    const at = page.getByLabel('Timeline playhead');
    await at.fill('6');
    await expect(page.getByLabel('Approximate geometry at 6.00 seconds', { exact: true })).toBeVisible();
    const stage = (await page.locator('svg.stage-overlay').boundingBox())!;
    const point = (x: number, y: number) => [stage.x + stage.width * (x / 14.222 + .5), stage.y + stage.height * (.5 - y / 8)] as const;
    await page.mouse.click(...point(-3.9, 2.4));
    const slider = page.getByRole('slider', { name: 'Fill opacity slider' });
    await expect(slider).toHaveValue('0.3');
    const canUndo = async () => {
      const item = await menuItems(page, 'Edit', 'Undo');
      const free = await item.isEnabled();
      await page.keyboard.press('Escape');
      return free;
    };
    expect(await canUndo()).toBe(false);
    const before = await picture(page);

    // Sixty steps of the slider, one on each frame of the screen, as a hand moves it.
    const steps = await slider.evaluate(async (input: HTMLInputElement) => {
      window.__evaluations = [];
      window.__draws = [];
      const write = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!;
      const moved: number[] = [];
      for (let step = 1; step <= 60; step += 1) {
        await new Promise(requestAnimationFrame);
        write.call(input, String(0.3 + step * 0.01));
        moved.push(performance.now());
        input.dispatchEvent(new Event('input', { bubbles: true }));
      }
      input.dispatchEvent(new Event('change', { bubbles: true }));
      return moved;
    });
    const settled = () => page.evaluate(() => window.__evaluations.every((item) => item.done !== null || item.aborted));
    await expect(slider).toHaveValue('0.9');
    await expect.poll(settled).toBe(true);
    await page.waitForTimeout(300);
    await expect.poll(settled).toBe(true);
    const { evaluations, draws } = await page.evaluate(() => ({ evaluations: window.__evaluations, draws: window.__draws }));
    // How long after a step the stage shows it, or something newer: the first answer to a request made after it, once drawn.
    const waits = steps.map((moved) => {
      const answer = evaluations.filter((item) => item.sent >= moved && item.done !== null).sort((left, right) => left.done! - right.done!)[0];
      const drawn = answer && draws.find((time) => time >= answer.done! - 1);
      return drawn === undefined ? null : drawn - moved;
    });
    const seen = waits.filter((wait) => wait !== null);
    const after = await picture(page);
    expect(after).not.toBe(before);
    await keep(testInfo, `stage-drag-${blocks}`, {
      steps: steps.length, evaluations: evaluations.length, discarded: evaluations.filter((item) => item.aborted).length,
      sentBytes: evaluations.reduce((sum, item) => sum + item.bytes, 0), receivedBytes: evaluations.reduce((sum, item) => sum + item.received, 0),
      medianMs: rounded(percentile(seen, .5)), p95Ms: rounded(percentile(seen, .95)),
    });
    // The very last step may be answered by the picture that is already there, once it is saved.
    expect(seen.length).toBeGreaterThanOrEqual(steps.length - 1);
    expect(percentile(seen, .95)).toBeLessThan(limit);
    // Only one request is on its way at a time, so a slow server is not sent a queue of old values.
    expect(evaluations.length).toBeLessThanOrEqual(steps.length + 1);

    // One drag is one step back, to exactly the picture from before, and one step forward again,
    // also while a slider still has the focus.
    await at.focus();
    await page.keyboard.press('Control+z');
    await expect(slider).toHaveValue('0.3');
    await expect.poll(() => picture(page)).toBe(before);
    expect(await canUndo()).toBe(false);
    await page.keyboard.press('Control+y');
    await expect(slider).toHaveValue('0.9');
    await expect.poll(() => picture(page)).toBe(after);
    await page.waitForTimeout(400);
    expect(await picture(page)).toBe(after);
    await page.keyboard.press('Control+z');
    await expect.poll(() => picture(page)).toBe(before);

    // Escape in the middle of a move leaves everything as it was.
    await page.mouse.move(...point(-3.9, 2.4));
    await page.mouse.down();
    await page.mouse.move(...point(-1, 0.3), { steps: 10 });
    await expect(page.locator('.stage-gizmo-ghost')).not.toHaveCount(0);
    await page.keyboard.press('Escape');
    await page.mouse.up();
    await expect(page.locator('.stage-gizmo-ghost')).toHaveCount(0);
    await expect.poll(() => picture(page)).toBe(before);
    expect(await canUndo()).toBe(false);

    // Playing sends the scene once at most and then only asks for the next moments.
    await at.fill('0');
    await page.evaluate(() => { window.__evaluations = []; });
    await page.getByRole('button', { name: 'Play timeline' }).click();
    await page.waitForTimeout(2500);
    await page.getByRole('button', { name: 'Pause playback' }).click();
    const played = await page.evaluate(() => window.__evaluations);
    const whole = played.filter((item) => !item.path.endsWith('evaluate-digest'));
    await keep(testInfo, `stage-playback-${blocks}`, {
      evaluations: played.length, wholeScenes: whole.length, discarded: played.filter((item) => item.aborted).length,
      sentBytes: played.reduce((sum, item) => sum + item.bytes, 0), receivedBytes: played.reduce((sum, item) => sum + item.received, 0),
    });
    expect(played.length).toBeGreaterThan(3);
    expect(whole.length).toBeLessThanOrEqual(1);
  });
}

test('a click track stays with the playhead after a step, a seek and ten turns of a loop', async ({ page }, testInfo) => {
  await watch(page);
  const project = await openScene(page, `Clicks ${Date.now().toString(36)}`, stressScene(30));
  const upload = await page.request.post(`/api/projects/${project.id}/assets`, { multipart: { file: { name: 'clicks.wav', mimeType: 'audio/wav', buffer: clickTrack(8) } } });
  expect(upload.status(), await upload.text()).toBe(201);
  const current = await (await page.request.get(`/api/projects/${project.id}`)).json();
  const tracks = [{ id: 'clicks', label: 'Clicks', kind: 'sfx', assetId: (await upload.json()).id, start: 0, trimStart: 0, duration: 6, volume: 1 }];
  const saved = await page.request.put(`/api/projects/${project.id}`, { data: { ...current, audioTracks: tracks, scenes: current.scenes.map((scene: object) => ({ ...scene, audioTracks: tracks })) } });
  expect(saved.status(), await saved.text()).toBe(200);
  await page.goto('/');
  await openProject(page, project.id);
  await page.getByLabel('Preview mode').selectOption('approximate');
  const at = page.getByLabel('Timeline playhead');
  await expect(at).toBeVisible();

  /** How far the sound is ahead of the playhead, in milliseconds, over a moment of playback. */
  const offset = () => at.evaluate(async (range: HTMLInputElement) => {
    const found: number[] = [];
    for (let frame = 0; frame < 15; frame += 1) {
      await new Promise(requestAnimationFrame);
      const sound = window.__sounds.filter((item) => !item.stopped).at(-1);
      if (sound) found.push((sound.offset + (sound.context.currentTime - sound.when) * sound.rate - Number(range.value)) * 1000);
    }
    return found.sort((left, right) => left - right)[Math.floor(found.length / 2)];
  });
  const sounding = (more: number) => expect.poll(() => page.evaluate(() => window.__sounds.length)).toBeGreaterThanOrEqual(more);
  const play = page.getByRole('button', { name: 'Play timeline' });
  const pause = page.getByRole('button', { name: 'Pause playback' });

  await play.click();
  await sounding(1);
  await page.waitForTimeout(300);
  const start = await offset();
  await pause.click();
  const stopped = Number(await at.inputValue());
  for (let step = 0; step < 3; step += 1) await page.keyboard.press('ArrowRight');
  await expect.poll(async () => Number(await at.inputValue())).toBeGreaterThan(stopped + 0.06);
  await play.click();
  await sounding(2);
  await page.waitForTimeout(300);
  const step = await offset();
  await at.fill('3.5');
  await sounding(3);
  await page.waitForTimeout(300);
  const seek = await offset();
  await pause.click();

  await at.fill('1');
  await page.getByRole('button', { name: 'Set loop in' }).click();
  await at.fill('1.8');
  await page.getByRole('button', { name: 'Set loop out' }).click();
  await at.fill('1');
  const sounds = await page.evaluate(() => window.__sounds.length);
  await play.click();
  const loops: number[] = [];
  for (let turn = 1; turn <= 11; turn += 1) {
    await sounding(sounds + turn);
    await page.waitForTimeout(120);
    loops.push(await offset());
  }
  await pause.click();
  const drift = loops.at(-1)! - loops[0];
  await keep(testInfo, 'audio-offset', { startMs: rounded(start), afterStepMs: rounded(step), afterSeekMs: rounded(seek), loopsMs: loops.map(rounded), driftMs: rounded(drift) });
  // The playhead is read from the page, which is up to one picture behind, and sound comes in blocks of about 10 ms.
  for (const value of [start, step, seek, ...loops]) expect(Math.abs(value)).toBeLessThan(80);
  expect(Math.abs(drift)).toBeLessThan(40);
  // No sound of an earlier turn is left running.
  await expect.poll(() => page.evaluate(() => window.__sounds.filter((item) => !item.stopped).length)).toBe(0);
});
