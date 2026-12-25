// Production React profiling of an actual StudioWorkspace playing the bundled parabola lesson.
// Run from the repository root: node scripts/performance/workspace-playback.mjs [baseline-build-directory]
// Or remeasure a captured build: node scripts/performance/workspace-playback.mjs --measure-only <dir>
// Compare two immutable captures without rebuilding: --compare-only <baseline-dir> <candidate-dir>
// No network/backend/account needed. Build paths are printed and retained for paired reruns.
// Set BENCH_BROWSER_CHANNEL=chrome for system Chrome; unset uses Playwright's pinned Chromium.
// ActualDuration is React's render work, not video render time or a frame rate.
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { existsSync, mkdtempSync, readdirSync, readFileSync, writeFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { pathToFileURL } from 'node:url';

const root = process.cwd();
const web = path.join(root, 'apps/web');
const require = createRequire(path.join(root, 'package.json'));
const { chromium } = require('playwright');
const { build } = await import(pathToFileURL(require.resolve('vite')).href);
const ts = require('typescript');
// Panels that the clock must not touch, and the small parts that follow it.
const still = ['StudioWorkspace', 'TopBar', 'BlocksDrawer', 'WorkspaceDock', 'GraphCanvas', 'PreviewPanel', 'TimelineRows', 'StatusBar'];
const measured = [...still, 'TimelineEditor', 'Playhead', 'Transport', 'ApproximatePreview'];
const measureOnly = process.argv[2] === '--measure-only' ? path.resolve(process.argv[3]) : null;
const compareOnly = process.argv[2] === '--compare-only';
const buildDir = (compareOnly ? path.resolve(process.argv[4]) : measureOnly) ?? mkdtempSync(path.join(tmpdir(), 'manim-workspace-profile-'));
const prior = compareOnly ? path.resolve(process.argv[3]) : !measureOnly && process.argv[2] && path.resolve(process.argv[2]);
const fixtureFile = path.join(root, 'examples/algebra_parabola.json');
const project = JSON.parse(readFileSync(fixtureFile, 'utf8'));
const venv = path.join(root, 'services/api/.venv', process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python');
const components = JSON.parse(execFileSync(existsSync(venv) ? venv : 'python', ['-B', '-c',
  'import json; from app.registry import list_components; print(json.dumps(list_components()))'],
{ cwd: path.join(root, 'services/api'), maxBuffer: 32 * 1024 * 1024 }).toString());
const numFrames = 40, warmup = 10, trials = 5;

if (!measureOnly && !compareOnly) await build({ root: web, configFile: path.join(web, 'vite.config.ts'), logLevel: 'error',
  resolve: { alias: [{ find: /^react-dom\/client$/, replacement: require.resolve('react-dom/profiling') }] },
  plugins: [{ name: 'workspace-playback-profile', enforce: 'pre',
    transform(source, id) {
      if (!id.includes('/apps/web/src/')) return;
      if (id.endsWith('/main.tsx')) {
        assert(source.includes('<React.StrictMode>'));
        return source.replace('<React.StrictMode>', '<React.StrictMode><React.Profiler id="workspace" onRender={window.__profileCommit}>')
          .replace('</React.StrictMode>', '</React.Profiler></React.StrictMode>');
      }
      if (!id.match(/\.tsx?$/) || !measured.some(name => source.includes('function ' + name + '('))
          && !id.endsWith('/transport/studioTransport.ts')) return;
      const ast = ts.createSourceFile(id, source, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX);
      const inserts = [];
      function visit(node) {
        const name = node.name?.getText(ast);
        if (node.body && ts.isBlock(node.body)) {
          if ((ts.isFunctionExpression(node) || ts.isFunctionDeclaration(node)) && measured.includes(name)) {
            inserts.push([node.body.getStart(ast) + 1, 'window.__profileRender(' + JSON.stringify(name) + ');']);
          } else if (ts.isMethodDeclaration(node) && name === 'emitTime' && id.endsWith('/transport/studioTransport.ts')) {
            inserts.push([node.body.getStart(ast) + 1, 'window.__profileTick();']);
          }
        }
        ts.forEachChild(node, visit);
      }
      visit(ast);
      for (const [pos, value] of inserts.sort((a,b) => b[0]-a[0])) source = source.slice(0,pos) + value + source.slice(pos);
      return source;
    },
  }],
  build: { outDir: buildDir, emptyOutDir: false },
});
console.log('Retained profile build:', buildDir);

const browser = await chromium.launch({ channel: process.env.BENCH_BROWSER_CHANNEL || undefined });
const samples = {};
try {
  async function trial(dir) {
    const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
    page.on('pageerror', error => console.error('pageerror:', error.message));
    try {
      const origin = 'http://127.0.0.1:19195';
      // Browser routing serves only compiled benchmark assets and fixed, public API fixture data.
      await page.route('**/*', async route => {
        const { origin: host, pathname } = new URL(route.request().url());
        if (host !== origin || route.request().method() !== 'GET') return route.abort();
        if (pathname.startsWith('/api/')) {
          const fixtures = {
            '/api/session': { hosted: false, account: null }, '/api/components': components,
            '/api/projects': [project], ['/api/projects/'+project.id]: project,
            '/api/examples': [project], '/api/health': { manimCE: 'fixture', ffmpeg: true, latex: true },
            '/api/renderer': { mode: 'local', available: true, defaultBackend: 'cairo' },
            '/api/account/storage': { renders: [] },
          };
          return route.fulfill({ json: fixtures[pathname] ?? [] });
        }
        const file = pathname === '/' ? 'index.html' : /^\/assets\/[\w.-]+$/.test(pathname) ? pathname.slice(1) : '';
        if (!file || !existsSync(path.join(dir,file))) return route.abort();
        return route.fulfill({ path: path.join(dir,file) });
      });
      await page.addInitScript(({warmup, numFrames}) => {

        // With the Blocks drawer open, so that the long block list is on the page too.
        localStorage.setItem('manim-studio.workbench', JSON.stringify({ drawer: 'blocks' }));
        let sample;
        const mounted = window.__profileMounted = {};
        const frame = () => new Promise(resolve => requestAnimationFrame(resolve));
        const time = () => Number(document.querySelector('[aria-label="Timeline playhead"]').value);
        window.__profileRun = async () => {
          for (let i = 0; i < warmup; i++) await frame();
          sample = { counts: {}, durations: [], timeEmissions: 0, from: time(), startMs: performance.now() };
          for (let i = 0; i < numFrames; i++) await frame();
          const done = sample; sample = undefined;
          done.to = time(); done.wallMs = performance.now() - done.startMs;
          return done;
        };
        window.__profileTick = () => { if(sample) sample.timeEmissions++; };
        window.__profileRender = name => {
          if (name === 'StudioWorkspace') window.__profileLastRootRender = performance.now();
          mounted[name] = true;
          if (sample) sample.counts[name] = (sample.counts[name] ?? 0) + 1;
        };
        window.__profileCommit = (_id,_phase,duration) => { if (sample) sample.durations.push(duration); };
      }, { warmup, numFrames });
      await page.goto(origin);
      const play = page.getByRole('button', { name: 'Play timeline', exact: true });
      await play.waitFor({ timeout: 20000 });
      await page.locator('.react-flow__node[data-id="parabola"]').waitFor();
      // All trials use a normal already-loaded scene, default Timeline dock/Manim preview, no render job.
      // Boot's 250ms debounced draft save is independent of playback. Do not charge it to a measured frame.
      await page.waitForFunction(() => Number.isFinite(window.__profileLastRootRender)
        && performance.now() - window.__profileLastRootRender > 600);
      const result = await page.evaluate(() => {
        const result = window.__profileRun();
        document.querySelector('[aria-label="Play timeline"]').click();
        return Promise.race([result, new Promise((_,reject) => setTimeout(() => reject(Error('No playback ticks')),10000))]);
      });
      assert(Number.isFinite(result.to) && Number.isFinite(result.from), 'timeline must expose its numeric playhead');
      assert(result.timeEmissions > 0 && result.to > result.from, 'the transport must play');
      assert(result.counts.Playhead > 0, 'the playhead must follow the clock');
      // A renamed or removed panel would otherwise count as one that never renders.
      const mounted = await page.evaluate(() => window.__profileMounted);
      const missing = [...still, 'TimelineEditor'].filter(name => !mounted[name]);
      assert.deepEqual(missing, [], 'these components were never rendered; update the list in this script');
      assert(result.durations.length > 0 && result.durations.some(x => x > 0), 'React production profiler must collect actual work');
      const total = result.durations.reduce((a,b)=>a+b,0);
      return { counts: Object.fromEntries(measured.map(name=>[name,result.counts[name]??0])),
        commits: result.durations.length, timeEmissions: result.timeEmissions, wallMs: result.wallMs,
        reactMsPerFrame: total / numFrames, reactMsPerTimelineUpdate: total / result.timeEmissions, from: result.from, to: result.to };
    } finally { await page.close(); }
  }
  const entries = prior ? [['baseline', prior],['candidate',buildDir]] : [['current',buildDir]];
  for (let n = 0; n < trials; n++) for (const [key, dir] of n%2 ? [...entries].reverse() : entries) {
    const result = await trial(dir);
    (samples[key] ??= []).push(result);
    console.log(key, n+1, JSON.stringify(result));
  }
  const median = values => [...values].sort((a,b)=>a-b)[Math.floor(values.length/2)];
  const medians = Object.fromEntries(Object.entries(samples).map(([key, results]) =>
    [key,median(results.map(x=>x.reactMsPerTimelineUpdate))]));
  const displayMedians = Object.fromEntries(Object.entries(samples).map(([key, results]) =>
    [key,median(results.map(x=>x.reactMsPerFrame))]));
  const buildDigests = Object.fromEntries(entries.map(([key,dir]) => {
    const hash = createHash('sha256');
    for (const file of ['index.html', ...readdirSync(path.join(dir,'assets')).sort().map(f=>'assets/'+f)]) {
      hash.update(file).update('\0').update(readFileSync(path.join(dir,file)));
    }
    return [key,hash.digest('hex')];
  }));
  const report = { fixture: 'algebra_parabola, Timeline dock, Manim empty preview, full registry',
    browser: browser.version(), components: components.length, measuredBrowserFrames: numFrames, warmupBrowserFrames: warmup,
    trials, samples, buildDigests, medianReactMsPerDisplayFrame: displayMedians, medianReactMsPerTimelineUpdate: medians,
    displayFrameSpeedup: prior ? displayMedians.baseline / displayMedians.candidate : undefined,
    timelineUpdateSpeedup: prior ? medians.baseline / medians.candidate : undefined };
  writeFileSync(path.join(buildDir,'result.json'),JSON.stringify(report,null,2));
  console.log(JSON.stringify({ browser: report.browser, registryComponents: report.components, buildDigests, displayMedians,
    perTimelineUpdateMedians: medians, perDisplayFrameSpeedup: report.displayFrameSpeedup, perTimelineUpdateSpeedup: report.timelineUpdateSpeedup }));
  if (prior) {
    assert(report.displayFrameSpeedup >= 2, 'Phase 2 target: halve React rendering work per display frame vs the pre-Phase-2 build');
    for (const result of samples.candidate) {
      for (const name of still) {
        assert.equal(result.counts[name],0,name+' must not render for a time-only update');
      }
      const elapsedSeconds = result.wallMs / 1000;
      assert(Math.abs(result.to-result.from-elapsedSeconds) < Math.max(.10, elapsedSeconds*.15),
        'live editor playback must advance in step with wall time, not seek backwards after a delayed render');
    }
  }
} finally { await browser.close(); }
