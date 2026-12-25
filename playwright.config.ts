import { defineConfig, devices } from '@playwright/test';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { apiPython, requireApiPython } from './e2e/python';

const apiPort = Number(process.env.MANIM_STUDIO_E2E_API_PORT ?? 8010);
const webPort = Number(process.env.MANIM_STUDIO_E2E_WEB_PORT ?? 5174);
const apiUrl = `http://127.0.0.1:${apiPort}`;
const webUrl = `http://127.0.0.1:${webPort}`;
const hostedUrl = process.env.MANIM_STUDIO_E2E_HOSTED_URL;
const dataDir = join(tmpdir(), `manim-studio-playwright-${process.pid}`);
const visionFixture = process.env.MANIM_STUDIO_E2E_VISION === '1';
const visionPort = Number(process.env.MANIM_STUDIO_E2E_VISION_PORT ?? 8022);
const visionUrl = `http://127.0.0.1:${visionPort}`;
const proposalFixture = process.env.MANIM_STUDIO_E2E_PROPOSALS === '1';
const proposalPort = Number(process.env.MANIM_STUDIO_E2E_PROPOSAL_PORT ?? 8023);
const proposalUrl = `http://127.0.0.1:${proposalPort}`;
// A private renderer that draws test patterns, for remote-contract.spec.ts alone: the editor then renders nothing itself.
const remoteFixture = process.env.MANIM_STUDIO_E2E_REMOTE === '1';
const remotePort = Number(process.env.MANIM_STUDIO_E2E_REMOTE_PORT ?? 8024);
const remoteUrl = `http://127.0.0.1:${remotePort}`;
// Without a fixture no provider is set up, whatever this computer's environment holds. A server that only counts takes
// the place of all of them, so a test can prove that nothing was called (and no key was used).
const providerFree = !visionFixture && !proposalFixture;
const noProviderPort = Number(process.env.MANIM_STUDIO_E2E_NO_PROVIDER_PORT ?? apiPort + 14);
const noProviderUrl = `http://127.0.0.1:${noProviderPort}`;
if (providerFree) process.env.MANIM_STUDIO_E2E_NO_PROVIDER_URL = noProviderUrl;

// Workers load this file again; the runner has checked the interpreter by then.
if (!hostedUrl && !process.env.TEST_WORKER_INDEX) requireApiPython();

export default defineConfig({
  testDir: './e2e',
  fullyParallel: false,
  forbidOnly: Boolean(process.env.CI),
  retries: process.env.CI ? 1 : 0,
  workers: 1,
  timeout: 240_000,
  expect: { timeout: 15_000 },
  reporter: process.env.CI ? 'github' : 'list',
  use: {
    ...devices['Desktop Chrome'],
    channel: 'chromium',
    baseURL: hostedUrl ?? webUrl,
    ignoreHTTPSErrors: process.env.MANIM_STUDIO_E2E_LOCAL_CERT === '1',
    // Hosted traces would record sign-in request bodies and session cookies, so they are never kept.
    trace: hostedUrl ? 'off' : 'retain-on-failure',
  },
  webServer: hostedUrl ? undefined : [
    ...(visionFixture ? [{ command: `node e2e/fixtures/vision-provider.mjs ${visionPort}`, url: `${visionUrl}/health`, timeout: 10_000 }] : []),
    ...(proposalFixture ? [{ command: `node e2e/fixtures/proposal-provider.mjs ${proposalPort}`, url: `${proposalUrl}/health`, timeout: 10_000 }] : []),
    ...(providerFree ? [{ command: `node e2e/fixtures/no-provider.mjs ${noProviderPort}`, url: `${noProviderUrl}/health`, timeout: 10_000 }] : []),
    ...(remoteFixture ? [{ command: `node e2e/fixtures/private-renderer.mjs ${remotePort} "${apiPython}" "${dataDir}"`, url: `${remoteUrl}/health`, timeout: 120_000 }] : []),
    {
      command: `"${apiPython}" -m uvicorn app.main:app --host 127.0.0.1 --port ${apiPort}`,
      cwd: 'services/api',
      url: `${apiUrl}/api/health`,
      timeout: 120_000,
      reuseExistingServer: !process.env.CI && !visionFixture && !proposalFixture && !remoteFixture,
      env: {
        ...process.env,
        MANIM_STUDIO_DATA_DIR: dataDir,
        MANIM_STUDIO_LLM_PROVIDER: 'openai',
        MANIM_STUDIO_QDRANT_URL: '',
        MANIM_STUDIO_VISION_MODEL: visionFixture ? 'fixture-vision' : '',
        ...(providerFree ? {
          MANIM_STUDIO_LLM_MODEL: '',
          MANIM_STUDIO_OPENAI_BASE_URL: `${noProviderUrl}/v1`,
          MANIM_STUDIO_OLLAMA_URL: noProviderUrl,
          OPENAI_API_KEY: '',
        } : {}),
        ...(remoteFixture ? {
          MANIM_STUDIO_RENDER_QUEUE: 'remote',
          MANIM_STUDIO_RENDERER_URL: remoteUrl,
          MANIM_STUDIO_RENDERER_TOKEN_FILE: join(dataDir, 'renderer.token'),
          MANIM_STUDIO_RENDERER_NAME: 'test-renderer',
          MANIM_STUDIO_RENDERER_POLL_SECONDS: '0.5',
        } : {}),
        ...(visionFixture ? {
          MANIM_STUDIO_VISION_PROVIDER: 'openai',
          MANIM_STUDIO_OPENAI_BASE_URL: `${visionUrl}/v1`,
          OPENAI_API_KEY: 'fixture-only',
        } : {}),
        ...(proposalFixture ? {
          MANIM_STUDIO_LLM_MODEL: 'fixture-proposal',
          MANIM_STUDIO_OPENAI_BASE_URL: `${proposalUrl}/v1`,
          OPENAI_API_KEY: 'fixture-only',
        } : {}),
      },
    },
    {
      command: `npm run dev --workspace @manim-studio/web -- --host 127.0.0.1 --port ${webPort}`,
      url: webUrl,
      timeout: 120_000,
      reuseExistingServer: !process.env.CI,
      env: {
        ...process.env,
        MANIM_STUDIO_API_TARGET: apiUrl,
      },
    },
  ],
});
