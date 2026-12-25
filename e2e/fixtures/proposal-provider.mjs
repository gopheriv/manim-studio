import assert from 'node:assert/strict';
import { createServer } from 'node:http';
import { setTimeout } from 'node:timers/promises';

const server = createServer(async (request, response) => {
  response.setHeader('Content-Type', 'application/json');
  if (request.url === '/health') {
    response.end('{}');
    return;
  }
  if (request.method === 'GET' && request.url === '/v1/models') {
    response.end(JSON.stringify({ object: 'list', data: [{ id: 'fixture-proposal', object: 'model' }] }));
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
    const format = body.text.format.name;
    if (format === 'manim_math_storyboard') {
      // The AI pipeline plans a two-beat storyboard; each beat is lowered by the graph generator below.
      const { request: prompt } = JSON.parse(body.input[1].content);
      const beat = (id, title, description, claims = []) => ({
        id, title, narration: `${title} for: ${prompt}`.slice(0, 380), durationSeconds: 1,
        objects: [{ id: `${id}_shape`, role: 'shape', description, componentHint: null, region: 'center' }],
        actions: [{ verb: 'introduce', targets: [`${id}_shape`], description: `Create ${description}` }], claims,
      });
      const storyboard = { schemaVersion: 'm2m.msir.v1', title: 'Fixture storyboard', learningGoal: 'See a circle drawn twice.',
        audience: 'Test', beats: [beat('first', 'Draw a circle', 'a circle'), beat('second', 'Draw another circle', 'a second circle',
          // The fixture generator adds no check block, so the editor must report the first claim as not checked. The
          // second has a check planned in the storyboard, which the pipeline adds itself.
          [{ kind: 'other', statement: 'The circles have different colors', check: null, required: false, objectIds: [] },
            { kind: 'equation', statement: '1 + 1 = 2', required: true, objectIds: ['first_shape', 'second_shape'],
              check: { operation: 'equivalent', expression: '1 + 1', expected: '2', point: null, direction: null,
                interval: null, subjectId: 'count_label' } }])] };
      storyboard.beats[1].objects.push({ id: 'count_label', role: 'label', description: 'Text showing 1 + 1 = 2',
        componentHint: 'typography.text', region: 'bottom' });
      storyboard.beats[1].actions.push({ verb: 'introduce', targets: ['count_label'], description: 'Write the text label' });
      response.end(JSON.stringify({ status: 'completed', output_text: JSON.stringify(storyboard), usage: { input_tokens: 800, output_tokens: 120 } }));
      return;
    }
    if (format === 'manim_vision_review') {
      response.end(JSON.stringify({ status: 'completed', output_text: JSON.stringify({ status: 'clear', issues: [] }) }));
      return;
    }
    assert.equal(format, 'manim_graph_addition');
    const { request: prompt, components, existingTimeline } = JSON.parse(body.input[1].content);
    if (request.url.endsWith('/input_tokens')) {
      response.end(JSON.stringify({ object: 'response.input_tokens', input_tokens: 1000 }));
      return;
    }
    assert.equal(body.store, false);
    const start = Math.max(0, ...existingTimeline.map((event) => event.start + event.duration));
    const beat = prompt.match(/^Beat ([12])\/2 of 'Fixture storyboard'/)?.[1];
    const result = beat ? (() => {
      const id = beat === '1' ? 'first' : 'second';
      const nodes = [
        { id: `${id}_shape`, componentId: 'geometry.circle', parameters: [
          { name: 'radius', value: id === 'first' ? 0.8 : 1.3 }, { name: 'color', value: id === 'first' ? '#f5be67' : '#6de8dd' },
        ] },
        { id: `${id}_create`, componentId: 'animation.create' },
      ];
      const edges = [{ source: `${id}_shape`, target: `${id}_create`, sourceHandle: 'object', targetHandle: 'object' }];
      const timeline = [{ nodeId: `${id}_create`, start, duration: 1 }];
      if (id === 'second') {
        nodes.push({ id: 'count_label', componentId: 'typography.text', parameters: [
          { name: 'text', value: '1 + 1 = 2' }, { name: 'y', value: -2.5 },
        ] }, { id: 'count_write', componentId: 'animation.write' }, { id: 'count_hold', componentId: 'animation.wait' });
        edges.push({ source: 'count_label', target: 'count_write', sourceHandle: 'object', targetHandle: 'object' });
        timeline.push({ nodeId: 'count_write', start: start + 1, duration: 1 },
          { nodeId: 'count_hold', start: start + 2, duration: 0.75 });
      }
      return { nodes, edges, timeline, summary: 'Draw the planned circle and reveal the count.' };
    })() : prompt.includes('overlapping') ? {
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
// A disposable hosted stack runs this fixture in its own container on the private Compose network.
});
// Node closes an idle connection after five seconds. The API keeps its connections, and a request sent at that very
// moment is reset. Real providers wait much longer.
server.keepAliveTimeout = 0;
server.listen(Number(process.argv[2]), process.argv[3] ?? '127.0.0.1');
