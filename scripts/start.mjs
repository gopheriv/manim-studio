// Starts Manim Studio for someone who wants to use it: checks what is needed, installs the locked packages when they
// changed, runs the API and the editor, and says where to open it. Developers use `npm run dev:api` and `npm run dev`.
//
//   npm start
//   npm start -- --port 5180 --api-port 8010
import { spawn, spawnSync } from 'node:child_process';
import { existsSync, statSync } from 'node:fs';
import { createRequire } from 'node:module';
import { connect } from 'node:net';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { parseArgs } from 'node:util';

const root = dirname(dirname(fileURLToPath(import.meta.url)));
const windows = process.platform === 'win32';
const say = (text) => console.log(text);
const stop = (text) => { console.error(`\n${text}`); process.exit(1); };
const has = (command, flag = '--version') => spawnSync(command, [flag], { stdio: 'ignore' }).status === 0;
const byPlatform = (win, mac, linux) => (windows ? win : process.platform === 'darwin' ? mac : linux);

function readPorts() {
  try {
    const { values } = parseArgs({ options: { port: { type: 'string', default: '5173' }, 'api-port': { type: 'string', default: '8000' } } });
    const ports = { web: Number(values.port), api: Number(values['api-port']) };
    if (Object.values(ports).every((port) => Number.isInteger(port) && port > 0 && port < 65536)) return ports;
  } catch { /* explained below */ }
  return stop('Usage: npm start -- [--port 5173] [--api-port 8000]');
}

// Asks who answers instead of trying to listen: Windows lets two programs listen on one port. `localhost` can mean either address.
const someoneAnswers = (port, host) => new Promise((resolve) => {
  const socket = connect({ port, host, timeout: 1000 });
  const end = (answered) => { socket.destroy(); resolve(answered); };
  socket.once('connect', () => end(true)).once('error', () => end(false)).once('timeout', () => end(false));
});
const isFree = async (port) => !await someoneAnswers(port, '127.0.0.1') && !await someoneAnswers(port, '::1');

function checkTools() {
  // Windows allows 260 characters for a whole path, and Manim's working files add about 150 to the folder's own.
  if (windows && root.length > 100) {
    say(`The path of this folder has ${root.length} characters, which is too long for Windows: some renders will fail. Move the folder to a shorter place, for example C:\\manim-studio.`);
  }
  const [major, minor] = process.versions.node.split('.').map(Number);
  if (major < 22 || (major === 22 && minor < 12)) stop(`Node.js 22.12 or newer is needed; this is ${process.versions.node}. Get it from https://nodejs.org`);
  if (!has('uv')) stop('uv is needed to install and run the Python part. See https://docs.astral.sh/uv/getting-started/installation/ and open a new terminal afterwards.');
  if (!has('ffmpeg', '-version') || !has('ffprobe', '-version')) {
    say(`FFmpeg was not found. You can edit and preview, but not export videos. To install it: ${byPlatform(
      'winget install Gyan.FFmpeg', 'brew install ffmpeg', 'sudo apt install ffmpeg')}, then open a new terminal.`);
  }
}

function install() {
  say('Checking the Python packages. The first time this downloads ManimCE and can take a few minutes.');
  if (spawnSync('uv', ['sync', '--project', 'services/api', '--quiet'], { cwd: root, stdio: 'inherit' }).status !== 0) {
    stop(`The Python packages could not be installed; the reason is above.${byPlatform('', ' ManimCE needs Cairo and Pango: brew install cairo pango pkg-config',
      ' ManimCE needs build tools: sudo apt install build-essential python3-dev libcairo2-dev libpango1.0-dev pkg-config')}`);
  }
  const installed = join(root, 'node_modules', '.package-lock.json');
  if (existsSync(installed) && statSync(installed).mtimeMs >= statSync(join(root, 'package-lock.json')).mtimeMs) return;
  say('Installing the editor packages.');
  const npm = process.env.npm_execpath;
  if (!npm) stop('Run this with npm: npm start');
  if (spawnSync(process.execPath, [npm, 'ci', '--no-audit', '--no-fund'], { cwd: root, stdio: 'inherit' }).status !== 0) {
    stop('The editor packages could not be installed; the reason is above.');
  }
}

const running = [];
let stopping = false;
function shutDown(code) {
  if (stopping) return;
  stopping = true;
  for (const child of running) {
    if (child.exitCode !== null) continue;
    // `uv run` starts Python as its own process, which has to stop with it.
    if (windows) spawnSync('taskkill', ['/PID', String(child.pid), '/T', '/F'], { stdio: 'ignore' });
    else child.kill('SIGTERM');
  }
  process.exit(code);
}

function run(name, command, args, options) {
  const child = spawn(command, args, { stdio: ['ignore', 'inherit', 'inherit'], ...options });
  child.once('error', (error) => { console.error(`${name} could not start: ${error.message}`); shutDown(1); });
  child.once('exit', (code) => { if (!stopping) { console.error(`\n${name} stopped (code ${code}). Closing Manim Studio.`); shutDown(1); } });
  running.push(child);
}

async function answers(url) {
  try { return (await fetch(url, { signal: AbortSignal.timeout(3000) })).ok; } catch { return false; }
}

const ports = readPorts();
checkTools();
for (const [port, flag] of [[ports.api, '--api-port'], [ports.web, '--port']]) {
  if (!await isFree(port)) {
    stop(`Port ${port} is already in use. If Manim Studio is already running, open http://localhost:${ports.web}. Otherwise choose another port: npm start -- ${flag} ${port + 10}`);
  }
}
install();

process.on('SIGINT', () => shutDown(0));
process.on('SIGTERM', () => shutDown(0));
say('Starting Manim Studio.');
const settings = existsSync(join(root, '.env')) ? ['--env-file', '.env'] : [];
run('The API', 'uv', ['run', '--no-sync', '--project', 'services/api', 'uvicorn', 'app.main:app', '--app-dir', 'services/api',
  '--port', String(ports.api), '--log-level', 'warning', ...settings],
{ cwd: root, env: { PYTHONWARNINGS: 'ignore::SyntaxWarning', ...process.env } }); // Harmless ones in a dependency.
const vite = createRequire(join(root, 'apps', 'web', 'package.json')).resolve('vite/package.json');
run('The editor', process.execPath, [join(dirname(vite), 'bin', 'vite.js'), '--port', String(ports.web), '--strictPort', '--logLevel', 'warn'],
  { cwd: join(root, 'apps', 'web'), env: { ...process.env, MANIM_STUDIO_API_TARGET: `http://127.0.0.1:${ports.api}` } });

const deadline = Date.now() + 120_000;
while (!(await answers(`http://127.0.0.1:${ports.api}/api/health`) && await answers(`http://localhost:${ports.web}/`))) {
  if (Date.now() > deadline) { console.error('\nManim Studio did not start within two minutes.'); shutDown(1); }
  await new Promise((resolve) => setTimeout(resolve, 400));
}
say(`\nManim Studio is ready: http://localhost:${ports.web}\nPress Ctrl+C here to stop it.`);
