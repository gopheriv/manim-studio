import { defineConfig, devices } from '@playwright/test';
import { existsSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';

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

const venvPython = process.platform === 'win32'
  ? resolve('services/api/.venv/Scripts/python.exe')
  : resolve('services/api/.venv/bin/python');
const apiPython = process.env.MANIM_STUDIO_E2E_PYTHON
  ?? (existsSync(venvPython) ? JSON.stringify(venvPython) : 'python');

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
    {
      command: `${apiPython} -m uvicorn app.main:app --host 127.0.0.1 --port ${apiPort}`,
      cwd: 'services/api',
      url: `${apiUrl}/api/health`,
      timeout: 120_000,
      reuseExistingServer: !process.env.CI && !visionFixture && !proposalFixture,
      env: {
        ...process.env,
        MANIM_STUDIO_DATA_DIR: dataDir,
        MANIM_STUDIO_LLM_PROVIDER: 'openai',
        MANIM_STUDIO_QDRANT_URL: '',
        MANIM_STUDIO_VISION_MODEL: visionFixture ? 'fixture-vision' : '',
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
