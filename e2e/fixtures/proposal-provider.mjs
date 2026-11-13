import assert from 'node:assert/strict';
import { createServer } from 'node:http';
import { setTimeout } from 'node:timers/promises';

createServer(async (request, response) => {
  response.setHeader('Content-Type', 'application/json');
  if (request.url === '/health') {
    response.end('{}');
    return;
  }
  if (request.method !== 'POST' || !['/v1/responses', '/v1/responses/input_tokens'].includes(request.url)) {
    response.writeHead(404).end('{}');
    return;
  }
  try {
    const chunks = [];
    for await (const chunk of request) chunks.push(chunk);
    const body = JSON.parse(Buffer.concat(chunks).toString());
    assert.equal(request.headers.authorization, 'Bearer fixture-only');
    assert.equal(body.model, 'fixture-proposal');
    assert.equal(body.text.format.name, 'manim_graph_addition');
    const { request: prompt, components, existingTimeline } = JSON.parse(body.input[1].content);
    if (request.url.endsWith('/input_tokens')) {
      response.end(JSON.stringify({ object: 'response.input_tokens', input_tokens: 1000 }));
      return;
    }
    assert.equal(body.store, false);
    const start = Math.max(0, ...existingTimeline.map((event) => event.start + event.duration));
    const result = prompt.includes('overlapping') ? {
      nodes: ['first', 'second'].flatMap((id) => [
        { id: `${id}-label`, componentId: 'typography.text', parameters: [{ name: 'text', value: `${id} label` }] },
        { id: `${id}-show`, componentId: 'animation.fade_in' },
      ]),
      edges: ['first', 'second'].map((id) => ({ source: `${id}-label`, target: `${id}-show`, sourceHandle: 'object', targetHandle: 'object' })),
      timeline: ['first', 'second'].map((id) => ({ nodeId: `${id}-show`, start, duration: 0.5 })),
      summary: 'Reveal two text labels.',
    } : {
      nodes: [{ id: 'reviewed-circle', componentId: 'geometry.circle' }, { id: 'reviewed-create', componentId: 'animation.create' }],
      edges: [{ source: 'reviewed-circle', target: 'reviewed-create', sourceHandle: 'object', targetHandle: 'object' }],
      timeline: [{ nodeId: 'reviewed-create', start, duration: 1 }],
      summary: 'Draw a new circle.',
    };
    for (const node of result.nodes) assert.ok(components.some((item) => item.id === node.componentId));
    if (prompt.includes('after reload')) await setTimeout(4500);
    response.end(JSON.stringify({ status: 'completed', output_text: JSON.stringify(result),
      usage: { input_tokens: 1000, output_tokens: 150 } }));
  } catch (error) {
    response.writeHead(422).end(JSON.stringify({ error: { message: error.message } }));
  }
}).listen(Number(process.argv[2]), '127.0.0.1');
