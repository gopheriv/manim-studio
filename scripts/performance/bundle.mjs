// Usage: node scripts/performance/bundle.mjs [dist/assets] [candidate/dist/assets]
// Reports independent gzip compression per file, like separate HTTP responses.
// This is shipped JS/CSS size, not first-load transfer, parse time or FPS.
import { readdirSync, readFileSync } from 'node:fs';
import { basename, join, relative, resolve } from 'node:path';
import { gzipSync } from 'node:zlib';

const OLD = /^(?:MonacoCodeEditor-[\w-]+\.(?:js|css)|editor\.worker-[\w-]+\.js|python-[\w-]+\.js)$/;
const NEW = /^PythonSource-[\w-]+\.(?:js|css)$/;
function list(dir) {
  return readdirSync(dir, { withFileTypes: true })
    .flatMap((e) => e.isDirectory() ? list(join(dir, e.name)) : [join(dir, e.name)]);
}
function sum(files) {
  return files.reduce((a, f) => ({ raw: a.raw + f.raw, gzip: a.gzip + f.gzip }), { raw: 0, gzip: 0 });
}
function inventory(dir) {
  const root = resolve(dir);
  const files = list(root).filter((p) => /\.(?:js|css)$/.test(p)).sort().map((p) => {
    const b = readFileSync(p);
    return { name: relative(root, p).replaceAll('\\', '/'), raw: b.length, gzip: gzipSync(b).length };
  });
  if (!files.some((f) => /^index-[\w-]+\.js$/.test(basename(f.name)))) throw Error('Not a Vite assets directory: ' + root);
  const before = files.filter((f) => OLD.test(basename(f.name)));
  const after = files.filter((f) => NEW.test(basename(f.name)));
  if (!!before.length === !!after.length) throw Error('Missing or mixed editor assets. Use a fresh build: ' + root);
  const editor = before.length ? before : after;
  return { directory: root, fileCount: files.length, total: sum(files), editor: sum(editor), editorFiles: editor };
}

const args = process.argv.slice(2);
if (args.length > 2) throw Error('Usage: node scripts/performance/bundle.mjs [dist/assets] [candidate/dist/assets]');
const first = inventory(args[0] ?? 'apps/web/dist/assets');
if (args[1]) {
  const second = inventory(args[1]);
  console.log(JSON.stringify({
    before: first, after: second,
    ratioBeforeOverAfter: Object.fromEntries(['total', 'editor'].map((k) =>
      [k, { raw: first[k].raw / second[k].raw, gzip: first[k].gzip / second[k].gzip }])),
  }, null, 2));
} else console.log(JSON.stringify(first, null, 2));
