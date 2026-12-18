// Usage: node scripts/performance/timeline.mjs [baseline-ref] [number-of-animation-rows]
import { createHash } from 'node:crypto';
import { execFileSync } from 'node:child_process';
import { mkdtempSync, mkdirSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { chromium } from 'playwright';
import { build } from 'vite';

const here = path.dirname(fileURLToPath(import.meta.url));
const root = path.resolve(here, '../..');
const bundled = process.argv[3] === 'lesson';
const rows = bundled ? 5 : Number(process.argv[3] ?? 120);
if (!Number.isInteger(rows) || rows < 1 || rows > 1000) throw Error('rows must be an integer in [1,1000]');
const git = (...args) => execFileSync('git', args, { cwd: root, maxBuffer: 32 * 1024 * 1024 });
const ref = git('rev-parse', '--verify', '--end-of-options', (process.argv[2] ?? '775a75b') + '^{commit}').toString().trim();
const lesson = bundled ? JSON.parse(git('show', ref + ':examples/algebra_parabola.json').toString()) : null;
const temp = mkdtempSync(path.join(tmpdir(), 'manim-timeline-bench-'));
let browser;
try {
  const baseline = path.join(temp, 'base');
  mkdirSync(baseline);
  execFileSync('tar', ['-xf', '-', '-C', baseline], { input: git('archive', ref, 'apps/web/src') });
  async function bundle(checkout) {
    const result = await build({ configFile: false, root, logLevel: 'error', publicDir: false,
      resolve: { alias: { '@bench-source': path.join(checkout, 'apps/web/src') }, dedupe: ['react', 'react-dom', 'lucide-react'] },
      define: { 'process.env.NODE_ENV': '"production"' },
      build: { write: false, lib: { entry: path.join(here, 'timeline-fixture.jsx'), name: 'TimelineBench', formats: ['iife'] } },
    });
    const outputs = (Array.isArray(result) ? result : [result]).flatMap(r => r.output);
    const code = outputs.find(o => o.type === 'chunk')?.code;
    const css = outputs.find(o => o.type === 'asset' && o.fileName.endsWith('.css'))?.source;
    if (!code || !css) throw Error('Missing fixture bundle or stylesheet');
    return { code, css: String(css), digest: createHash('sha256').update(code).update(css).digest('hex') };
  }
  const cases = { baseline: await bundle(baseline), candidate: await bundle(root) };
  const channel = process.env.BENCH_BROWSER_CHANNEL || undefined;
  browser = await chromium.launch({ channel });
  const samples = { baseline: [], candidate: [] };
  for (let trial = 0; trial < 5; trial++) {
    for (const name of (trial % 2 ? ['candidate', 'baseline'] : ['baseline', 'candidate'])) {
      const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
      try {
        await page.setContent('<main id="root" style="width:1320px;height:640px"></main>');
        await page.addStyleTag({ content: cases[name].css });
        await page.addScriptTag({ content: cases[name].code });
        await page.evaluate(config => window.setupTimelineBench(config), { rows, lesson });
        await page.evaluate(() => window.runTimelineBench(8));
        const ms = await page.evaluate(() => window.runTimelineBench(60));
        samples[name].push(ms);
        console.log(`${name} trial ${trial + 1}: ${ms.toFixed(3)} ms/tick`);
      } finally { await page.close(); }
    }
  }
  const median = values => [...values].sort((a,b) => a - b)[Math.floor(values.length / 2)];
  const before = median(samples.baseline), after = median(samples.candidate);
  const speedup = before / after;
  const minimumSpeedup = bundled ? 1 / 1.2 : 2;
  console.log(JSON.stringify({ baseline: ref, candidateHead: git('rev-parse','HEAD').toString().trim(),
    candidateSource: 'working tree', compiledSha256: { baseline: cases.baseline.digest, candidate: cases.candidate.digest },
    fixture: bundled ? 'examples/algebra_parabola.json' : 'dense mixed stress fixture', browser: browser.version(), rows, warmupTicks: 8, measuredTicks: 60,
    trialMeansMsPerTick: samples, medianBefore: before, medianAfter: after, speedup, minimumSpeedup }, null, 2));
  if (speedup < minimumSpeedup) process.exitCode = 1;
} finally {
  try { await browser?.close(); } finally {
    if (path.dirname(temp) === tmpdir() && path.basename(temp).startsWith('manim-timeline-bench-')) rmSync(temp, { recursive: true, force: true });
  }
}
