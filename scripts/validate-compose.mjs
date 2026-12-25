// Checks docker-compose.yml alone and with every overlay, the way CI does. The values below only fill in what the
// hosted and renderer overlays insist on; nothing is started.
import { spawnSync } from 'node:child_process';

const secrets = { POSTGRES_PASSWORD: 'check-only', MANIM_STUDIO_DB_APP_PASSWORD: 'check-only' };
const overlays = {
  base: null,
  dev: {},
  observability: {},
  hosted: { ...secrets, MANIM_STUDIO_PUBLIC_ORIGIN: 'https://check.example', MANIM_STUDIO_SANDBOX_DIR: '/tmp/check-sandbox', MANIM_STUDIO_TLS_DIR: '/tmp/check-tls' },
  renderer: { ...secrets, MANIM_STUDIO_RENDERER_BIND: '100.64.0.1', MANIM_STUDIO_RENDERER_TOKEN: 'check-only' },
};

let failed = false;
for (const [name, env] of Object.entries(overlays)) {
  const files = ['-f', 'docker-compose.yml', ...(env ? ['-f', `docker-compose.${name}.yml`] : [])];
  const result = spawnSync('docker', ['compose', ...files, 'config', '--quiet'], { stdio: 'inherit', env: { ...process.env, ...env } });
  if (result.error) {
    console.error('Docker with Compose v2 is needed for this check and was not found. CI runs the same check.');
    process.exit(1);
  }
  console.log(`${name}: ${result.status === 0 ? 'valid' : 'NOT valid'}`);
  failed ||= result.status !== 0;
}
process.exit(failed ? 1 : 0);
