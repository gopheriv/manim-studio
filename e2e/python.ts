import { execFileSync } from 'node:child_process';
import { existsSync } from 'node:fs';
import { resolve } from 'node:path';

const venv = resolve('services/api/.venv', process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python');
// The setting is often written with quotes, because it used to go into a shell command as it was.
const chosen = process.env.MANIM_STUDIO_E2E_PYTHON?.trim().replace(/^"(.*)"$/, '$1');

/** The interpreter with the API's packages: a plain path, ready for execFile. Quote it for a shell command. */
export const apiPython = chosen || (existsSync(venv) ? venv : process.platform === 'win32' ? 'python' : 'python3');

/** Says what is missing before a server start or a test fails with "command not found". */
export function requireApiPython(): string {
  try {
    execFileSync(apiPython, ['-c', 'import fastapi'], { stdio: ['ignore', 'ignore', 'pipe'], timeout: 60_000 });
  } catch (error) {
    throw new Error(`The browser tests need a Python with the API's packages, and "${apiPython}" is not one. `
      + 'Run "uv sync --project services/api", or set MANIM_STUDIO_E2E_PYTHON to its path.', { cause: error });
  }
  return apiPython;
}
