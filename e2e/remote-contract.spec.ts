import { readFile } from 'node:fs/promises';
import { expect, test } from '@playwright/test';
import { chooseQuality, openProject } from './catalog-helpers';
import { clickTrack } from './fixtures/stress-scene';

// The editor with a private renderer of its own (e2e/fixtures/private-renderer.mjs). It draws test patterns, so this
// checks the round trip and not Manim: connect, submit, lose the connection, resume, subtitles, cancel.
test.skip(process.env.MANIM_STUDIO_E2E_REMOTE !== '1', 'Needs MANIM_STUDIO_E2E_REMOTE=1, which starts the stand-in renderer');
const gateway = `http://127.0.0.1:${process.env.MANIM_STUDIO_E2E_REMOTE_PORT ?? 8024}`;

test('a remote render survives a lost connection, plays with subtitles, and a cancelled one leaves nothing behind', async ({ page, request }) => {
  const asked = async () => await (await request.get(`${gateway}/test/asked`)).json() as string[];
  const { project } = JSON.parse(await readFile('e2e/fixtures/circle-scene.json', 'utf8'));
  const made = await request.post('/api/projects', { data: { name: `Remote ${Date.now().toString(36)}`, graph: project.graph, timeline: project.timeline, scene: project.scene } });
  expect(made.status(), await made.text()).toBe(201);
  const { id } = await made.json();
  const upload = await request.post(`/api/projects/${id}/assets`, { multipart: { file: { name: 'voice.wav', mimeType: 'audio/wav', buffer: clickTrack(2) } } });
  expect(upload.status(), await upload.text()).toBe(201);
  const current = await (await request.get(`/api/projects/${id}`)).json();
  const audioTracks = [{ id: 'voice', label: 'Voice', kind: 'voiceover', assetId: (await upload.json()).id, start: 0, trimStart: 0, duration: 2, volume: 1, captionText: 'A circle appears.' }];
  const saved = await request.put(`/api/projects/${id}`, { data: { ...current, audioTracks, scenes: current.scenes.map((scene: object) => ({ ...scene, audioTracks })) } });
  expect(saved.status(), await saved.text()).toBe(200);

  await page.goto('/');
  await openProject(page, id);
  const renderer = page.getByRole('status', { name: 'Renderer status' });
  await expect(renderer).toHaveText('Renderer online', { timeout: 30_000 });
  const render = page.getByRole('button', { name: 'Render scene' });
  const started = page.waitForResponse((response) => response.request().method() === 'POST' && response.url().endsWith('/api/renders'));
  await render.click();
  const job = (await (await started).json()).id as string;
  const state = async () => await (await request.get(`/api/renders/${job}`)).json();
  await expect.poll(async () => (await state()).status, { timeout: 60_000 }).toBe('running');

  await request.get(`${gateway}/test/away`);
  const progress = page.locator('.render-progress');
  await expect(progress).toContainText('Reconnecting to your renderer', { timeout: 30_000 });
  expect((await state()).status).toBe('running');
  await request.get(`${gateway}/test/back`);
  await expect.poll(async () => (await state()).status, { timeout: 60_000 }).toBe('succeeded');
  // The same render went on: it was sent once, and the renderer's copy was deleted once this editor had it.
  await expect.poll(async () => (await asked()).filter((line) => line.startsWith('DELETE '))).toHaveLength(1);
  expect((await asked()).filter((line) => line === 'POST /api/renders')).toHaveLength(1);

  await page.getByLabel('Preview mode').selectOption('manim');
  const video = page.locator('video');
  await expect.poll(() => video.evaluate((element: HTMLVideoElement) => element.readyState), { timeout: 30_000 }).toBeGreaterThanOrEqual(2);
  const shown = await video.evaluate(async (element: HTMLVideoElement) => {
    element.muted = true;
    element.currentTime = 0.2;
    await element.play();
    await new Promise((resolve) => setTimeout(resolve, 700));
    element.pause();
    const track = element.textTracks[0];
    return { mode: track.mode, text: [...track.activeCues ?? []].map((cue) => (cue as VTTCue).text).join(' '), time: element.currentTime, size: [element.videoWidth, element.videoHeight] };
  });
  expect(shown).toMatchObject({ mode: 'showing', text: 'A circle appears.', size: [854, 480] });
  expect(shown.time).toBeGreaterThan(0.3);
  expect((await state()).hasAudio).toBe(true);

  await chooseQuality(page, 'Production');
  const second = page.waitForResponse((response) => response.request().method() === 'POST' && response.url().endsWith('/api/renders'));
  await render.click();
  const cancelled = (await (await second).json()).id as string;
  await expect.poll(async () => (await (await request.get(`/api/renders/${cancelled}`)).json()).status, { timeout: 60_000 }).toBe('running');
  await progress.getByRole('button', { name: 'Cancel render' }).click();
  await expect.poll(async () => (await (await request.get(`/api/renders/${cancelled}`)).json()).status).toBe('cancelled');
  // The renderer was told to stop, and its copy is gone too.
  await expect.poll(async () => (await asked()).filter((line) => /^POST .*\/cancel$/.test(line)), { timeout: 40_000 }).toHaveLength(1);
  await expect.poll(async () => new Set((await asked()).filter((line) => line.startsWith('DELETE '))).size, { timeout: 40_000 }).toBe(2);
  await expect(progress).toHaveCount(0);
  await expect(render).toBeEnabled();
});
