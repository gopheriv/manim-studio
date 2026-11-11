import { defineConfig, devices } from '@playwright/test';
import { tmpdir } from 'node:os';
import { join } from 'node:path';

const apiPort = Number(process.env.MANIM_STUDIO_E2E_API_PORT ?? 8010);
const webPort = Number(process.env.MANIM_STUDIO_E2E_WEB_PORT ?? 5174);
const apiUrl = `http://127.0.0.1:${apiPort}`;
const webUrl = `http://127.0.0.1:${webPort}`;
const dataDir = join(tmpdir(), `manim-studio-playwright-${process.pid}`);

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
    baseURL: webUrl,
    trace: 'retain-on-failure',
  },
  webServer: [
    {
      command: `python -m uvicorn app.main:app --host 127.0.0.1 --port ${apiPort}`,
      cwd: 'services/api',
      url: `${apiUrl}/api/health`,
      timeout: 120_000,
      reuseExistingServer: !process.env.CI,
      env: {
        ...process.env,
        MANIM_STUDIO_DATA_DIR: dataDir,
        MANIM_STUDIO_LLM_PROVIDER: 'openai',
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
