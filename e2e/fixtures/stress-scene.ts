/** A scene of exactly `count` blocks: a point that follows a tracker and leaves a trail, and rows of shapes that appear one after another. */
export function stressScene(count: number) {
  const nodes: Array<{ id: string; componentId: string; parameters?: Record<string, unknown>; placement?: { position: [number, number] }; position: { x: number; y: number } }> = [];
  const edges: Array<{ id: string; source: string; sourceHandle: string; target: string; targetHandle: string }> = [];
  const timeline: Array<{ id: string; nodeId: string; start: number; duration: number }> = [];
  const add = (id: string, componentId: string, parameters: Record<string, unknown> = {}) => {
    nodes.push({ id, componentId, parameters, position: { x: 240 * (nodes.length % 10), y: 120 * Math.floor(nodes.length / 10) } });
  };
  const wire = (source: string, sourceHandle: string, target: string, targetHandle: string) =>
    edges.push({ id: `${source}-${target}`, source, sourceHandle, target, targetHandle });
  const show = (id: string, start: number) => {
    add(`show-${id}`, 'animation.fade_in');
    wire(id, 'object', `show-${id}`, 'object');
    timeline.push({ id: `at-${id}`, nodeId: `show-${id}`, start, duration: 0.25 });
  };
  add('time', 'reactive.scalar_tracker', { value: 0 });
  add('sweep', 'animation.animate_tracker', { target_value: 6 });
  add('point', 'reactive.parametric_point', { x_expression: '5*cos(t)', y_expression: '1.5*sin(t)', radius: 0.12 });
  add('trail', 'reactive.trace_path', { width: 3 });
  wire('time', 'tracker', 'sweep', 'tracker');
  wire('time', 'tracker', 'point', 'tracker');
  wire('point', 'object', 'trail', 'object');
  show('point', 0);
  show('trail', 0);
  timeline.push({ id: 'at-sweep', nodeId: 'sweep', start: 0.25, duration: 6 });
  const shapes = (count - nodes.length) / 2;
  if (!Number.isInteger(shapes) || shapes < 1) throw new Error('A stress scene needs an even number of blocks, at least 8.');
  for (let index = 0; index < shapes; index += 1) {
    const id = `shape-${index}`;
    // The second shape has a value with a slider.
    if (index === 1) add(id, 'geometry.annulus', { inner_radius: 0.15, outer_radius: 0.45, fill_opacity: 0.3 });
    else add(id, 'geometry.circle', { radius: 0.3 });
    nodes.at(-1)!.placement = { position: [-5.4 + 1.2 * (index % 10), 2.4 - 1.2 * Math.floor(index / 10)] };
    show(id, Math.min(3, index * 0.05));
  }
  return { graph: { schemaVersion: '1.0.0', nodes, edges }, timeline, scene: { background: '#101722', quality: 'preview', frameRate: 30, frameWidth: 14.222, frameHeight: 8 } };
}

/** A mono 16-bit WAV with a short click every `every` seconds. Made in memory, so no sound file has to be kept. */
export function clickTrack(seconds: number, every = 0.5, rate = 8000): Buffer {
  const samples = seconds * rate;
  const wav = Buffer.alloc(44 + samples * 2);
  wav.write('RIFF', 0); wav.writeUInt32LE(36 + samples * 2, 4); wav.write('WAVEfmt ', 8);
  wav.writeUInt32LE(16, 16); wav.writeUInt16LE(1, 20); wav.writeUInt16LE(1, 22); wav.writeUInt32LE(rate, 24);
  wav.writeUInt32LE(rate * 2, 28); wav.writeUInt16LE(2, 32); wav.writeUInt16LE(16, 34); wav.write('data', 36); wav.writeUInt32LE(samples * 2, 40);
  for (let start = 0; start < samples; start += every * rate) {
    for (let at = 0; at < rate * 0.01; at += 1) wav.writeInt16LE(Math.round(20_000 * Math.sin((2 * Math.PI * 1000 * at) / rate)), 44 + (start + at) * 2);
  }
  return wav;
}
