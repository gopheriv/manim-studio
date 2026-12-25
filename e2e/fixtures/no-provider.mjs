// Stands in for every AI provider while none is set up, and counts who calls it. The answer must always be nobody.
import { createServer } from 'node:http';

const calls = [];
createServer((request, response) => {
  if (request.url === '/health' || request.url === '/calls') return response.end(JSON.stringify(calls));
  calls.push(`${request.method} ${request.url}`);
  response.writeHead(500).end();
}).listen(Number(process.argv[2]), '127.0.0.1');
