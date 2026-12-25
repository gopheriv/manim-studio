// A disposable private renderer behind a connection that a test can cut: the stand-in of services/api/scripts (the real
// renderer API with FFmpeg test patterns instead of Manim) and a small gateway in front of it. The editor only knows the
// gateway. Usage: node private-renderer.mjs PORT PYTHON DIRECTORY
import { spawn } from 'node:child_process';
import { randomBytes } from 'node:crypto';
import { mkdirSync, writeFileSync } from 'node:fs';
import { createServer, request as send } from 'node:http';
import { join } from 'node:path';

const [port, python, directory] = [Number(process.argv[2]), process.argv[3], process.argv[4]];
const inner = port + 100;
const tokenFile = join(directory, 'renderer.token');
const token = randomBytes(32).toString('hex');
mkdirSync(directory, { recursive: true });
writeFileSync(tokenFile, token);
const renderer = spawn(python, ['services/api/scripts/standin_renderer.py', '--data', join(directory, 'renderer'), '--token-file', tokenFile,
  '--port', String(inner), '--seconds', '6'], { stdio: 'inherit' });
renderer.on('exit', (code) => process.exit(code ?? 1));
for (const signal of ['SIGINT', 'SIGTERM']) process.on(signal, () => renderer.kill());

let away = false;
const asked = [];
createServer((request, response) => {
  if (request.url === '/health') {
    const probe = send({ port: inner, host: '127.0.0.1', path: '/api/renderer/identity', headers: { Authorization: `Bearer ${token}` } }, (answer) => {
      answer.resume();
      response.writeHead(answer.statusCode === 200 ? 200 : 503).end();
    });
    probe.on('error', () => response.writeHead(503).end());
    return probe.end();
  }
  if (request.url === '/test/asked') return response.end(JSON.stringify(asked));
  if (request.url === '/test/away' || request.url === '/test/back') {
    away = request.url.endsWith('away');
    return response.end('{}');
  }
  if (away) return request.socket.destroy();
  if (request.method !== 'GET') asked.push(`${request.method} ${request.url}`);
  const forward = send({ port: inner, host: '127.0.0.1', path: request.url, method: request.method, headers: request.headers }, (answer) => {
    response.writeHead(answer.statusCode, answer.headers);
    answer.pipe(response);
  });
  forward.on('error', () => response.destroy());
  request.pipe(forward);
}).listen(port, '127.0.0.1');
