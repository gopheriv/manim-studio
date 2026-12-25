import assert from 'node:assert/strict';
import { createServer } from 'node:http';

let requests = 0;
const server = createServer(async (request, response) => {
  response.setHeader('Content-Type', 'application/json');
  if (request.url === '/health') {
    response.end(JSON.stringify({ requests }));
    return;
  }
  if (request.method !== 'POST' || request.url !== '/v1/responses') {
    response.writeHead(404).end('{}');
    return;
  }
  requests += 1;
  try {
    const chunks = [];
    for await (const chunk of request) chunks.push(chunk);
    const body = JSON.parse(Buffer.concat(chunks).toString());
    assert.equal(request.headers.authorization, 'Bearer fixture-only');
    assert.equal(body.model, 'fixture-vision');
    assert.equal(body.store, false);
    assert.equal(body.text.format.strict, true);
    assert.equal(body.text.format.name, 'manim_vision_review');
    const [text, ...images] = body.input[1].content;
    const { objective, frames } = JSON.parse(text.text);
    assert.equal(objective, 'Keep the circle in frame.');
    assert.ok(images.length >= 1 && images.length <= 4 && frames.length === images.length);
    for (const image of images) {
      assert.equal(image.type, 'input_image');
      const pixels = Buffer.from(image.image_url.split(',')[1], 'base64');
      assert.equal(pixels.subarray(0, 8).toString('hex'), '89504e470d0a1a0a');
      assert.ok(pixels.readUInt32BE(16) > 0 && pixels.readUInt32BE(16) <= 768);
      assert.ok(pixels.readUInt32BE(20) > 0 && pixels.readUInt32BE(20) <= 768);
    }
    const frame = frames.find((item) => item.nodeIds.length) ?? frames.at(-1);
    const result = { status: 'needs_revision', issues: [{ type: 'objective_mismatch', frameId: frame.frameId,
      nodeId: frame.nodeIds[0] ?? null, severity: 'medium', description: 'Fixture finding on a verified frame.' }] };
    response.end(JSON.stringify({ status: 'completed', output: [{ type: 'message', content: [{ type: 'output_text', text: JSON.stringify(result) }] }] }));
  } catch (error) {
    response.writeHead(422).end(JSON.stringify({ error: { message: error.message } }));
  }
});
server.keepAliveTimeout = 0; // Never closes a connection the API may still use.
server.listen(Number(process.argv[2]), '127.0.0.1');
