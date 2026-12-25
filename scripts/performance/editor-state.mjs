// Run from the repository root with a modern Node (24+): node scripts/performance/editor-state.mjs [git-ref]
// Supplying a ref reads its app sources with git show, without checking out or modifying any files.
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { registerHooks, stripTypeScriptTypes } from 'node:module';
import { extname, relative, resolve, sep } from 'node:path';
import { performance } from 'node:perf_hooks';
import { fileURLToPath, pathToFileURL } from 'node:url';

const ref = process.argv[2];
const sourceRoot = resolve('apps/web/src') + sep;
if (ref && !/^[a-zA-Z0-9][a-zA-Z0-9._/~^:-]*$/.test(ref)) throw new Error('Expected a Git ref.');
// Load the actual app modules, including Vite-style extensionless relative imports, without a build.
registerHooks({
  resolve(specifier, context, next) {
    if (specifier.startsWith('.') && !extname(specifier)) {
      try {
        return next(specifier + '.ts', context);
      } catch (error) {
        if (error.code !== 'ERR_MODULE_NOT_FOUND') throw error;
      }
    }
    return next(specifier, context);
  },
  load(url, context, next) {
    if (ref && url.startsWith('file:') && url.endsWith('.ts')) {
      const filename = fileURLToPath(url);
      if (filename.startsWith(sourceRoot)) {
        const path = relative(process.cwd(), filename).split(sep).join('/');
        const data = execFileSync('git', ['show', `${ref}:${path}`], { encoding: 'utf8' });
        return { format: 'module', source: stripTypeScriptTypes(data), shortCircuit: true };
      }
    }
    return next(url, context);
  },
});
const fromRoot = (path) => import(pathToFileURL(resolve(path)).href);
const drafts = await fromRoot('apps/web/src/drafts.ts');
const listDrafts = drafts.listWorkspaceDraftSummaries ?? drafts.listWorkspaceDrafts;
const revision = await fromRoot('apps/web/src/sceneRevision.ts');
const { deepEqual } = await fromRoot('apps/web/src/utils/deepEqual.ts');

const graph = {
  schemaVersion: '1.0.0',
  nodes: Array.from({ length: 200 }, (_, i) => ({
    id: 'n' + i, componentId: 'geometry.circle',
    parameters: { radius: i % 12 + 1, color: '#abcdef', style: { opacity: 1, tags: ['lesson', 'circle'] } },
    position: { x: i * 4, y: i % 11 },
  })),
  edges: [],
};
const timeline = Array.from({ length: 70 }, (_, i) => ({ id: 't' + i, nodeId: 'n' + i, start: i * 2, duration: 1 }));
const scene = { background: '#101722', quality: 'preview', frameRate: 30, frameWidth: 14.222, frameHeight: 8 };
const alternateScene = { ...scene, quality: 'production' };
const audio = [];
const prefix = 'manim-studio.workspace-draft.v1:';

class StorageFixture {
  values = new Map();
  reads = 0;
  get length() { return this.values.size; }
  key(i) { return [...this.values.keys()][i] ?? null; }
  getItem(key) {
    if (key.startsWith(prefix)) this.reads++;
    return this.values.get(key) ?? null;
  }
  setItem(key, value) { this.values.set(key, value); }
  removeItem(key) { this.values.delete(key); }
}
const rawDrafts = Array.from({ length: 24 }, (_, i) => {
  const key = 'new:' + i;
  const at = new Date(Date.UTC(2026, 0, i + 1)).toISOString();
  const name = 'Draft ' + i;
  return [prefix + encodeURIComponent(key), JSON.stringify({
    key, projectId: null, projectName: name, dirty: true, updatedAt: at,
    project: { schemaVersion: '1.0.0', id: 'p' + i, name, graph, timeline, scene, createdAt: at, updatedAt: at },
  })];
});
function seed() {
  const store = new StorageFixture();
  for (const [key, value] of rawDrafts) store.setItem(key, value);
  return store;
}
const median = (numbers) => numbers.sort((a, b) => a - b)[Math.floor(numbers.length / 2)];
function coldList() {
  const store = seed();
  const start = performance.now();
  assert.equal(listDrafts(store).length, rawDrafts.length);
  return performance.now() - start;
}

const storage = seed();
for (let i = 0; i < 6; i++) listDrafts(storage);
const parse = JSON.parse;
let payloadParses = 0;
storage.reads = 0;
try {
  JSON.parse = (value, ...args) => {
    if (typeof value === 'string' && value.includes('"project":')) payloadParses++;
    return parse(value, ...args);
  };
  assert.equal(listDrafts(storage)[0].key, 'new:23');
} finally {
  JSON.parse = parse;
}
const fullReads = storage.reads;
const steadyListMedianMs = median(Array.from({ length: 15 }, () => {
  const t = performance.now();
  for (let i = 0; i < 5; i++) assert.equal(listDrafts(storage).length, rawDrafts.length);
  return (performance.now() - t) / 5;
}));

// As in apiGraph, every step has fresh serialized node wrappers but preserves the parameter references.
const steps = Array.from({ length: 24 }, (_, x) => ({
  ...graph,
  nodes: graph.nodes.map((n, i) => i === 0 ? { ...n, position: { ...n.position, x: x + 20 } } : { ...n }),
  edges: graph.edges.map((e) => ({ ...e })),
}));
function measureDrag() {
  const select = revision.createSceneContentSelector?.() ?? ((g) => g);
  let last, sceneId, compositionId, computations = 0;
  const sceneIds = new Set(), compositionIds = new Set();
  const start = performance.now();
  for (const step of steps) {
    const g = select(step);
    // Mirrors App + useRenderAndPreview's four useMemo calls. This times identity computation, not painting.
    if (g !== last) {
      sceneId = revision.sceneRevision('p', 's', g, timeline, scene);
      compositionId = revision.compositionRevision('p', 's', g, timeline, scene, audio, 'cairo');
      revision.sceneRevision('p', 's', g, timeline, alternateScene);
      revision.compositionRevision('p', 's', g, timeline, alternateScene, audio, 'cairo');
      computations += 4;
      last = g;
    }
    sceneIds.add(sceneId);
    compositionIds.add(compositionId);
  }
  return { ms: performance.now() - start, uniqueScene: sceneIds.size, uniqueComposition: compositionIds.size, computations };
}
measureDrag();
const drags = Array.from({ length: 7 }, measureDrag);
let visits = 0;
const params = new Proxy(graph.nodes[0].parameters, {
  ownKeys(obj) { visits++; return Reflect.ownKeys(obj); },
  get(obj, key) { visits++; return obj[key]; },
});
for (let i = 0; i < 1000; i++) assert.equal(deepEqual(params, params), true);

const metrics = {
  source: ref ?? 'working tree', node: process.version,
  drafts: rawDrafts.length, payloadKiB: Math.round(rawDrafts.reduce((n, p) => n + p[1].length, 0) / 1024),
  nodes: graph.nodes.length, timelineEvents: timeline.length, dragSteps: steps.length,
  coldListMedianMs: median(Array.from({ length: 7 }, coldList)), steadyListMedianMs,
  fullReadsPerList: fullReads, fullParsesPerList: payloadParses,
  dragMedianMs: median(drags.map((v) => v.ms)), revisionComputations: drags[0].computations,
  uniqueScene: drags[0].uniqueScene, uniqueComposition: drags[0].uniqueComposition, equalSameReferencePropertyVisits: visits,
};
console.log(JSON.stringify(metrics, null, 2));
if (drafts.listWorkspaceDraftSummaries) {
  assert.equal(fullReads, 0);
  assert.equal(payloadParses, 0);
}
if (revision.createSceneContentSelector) {
  assert.equal(metrics.uniqueScene, 1);
  assert.equal(metrics.uniqueComposition, 1);
  assert.equal(metrics.revisionComputations, 4);
}
assert.equal(visits, 0);
