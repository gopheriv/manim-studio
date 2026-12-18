import React from 'react';
import { createRoot } from 'react-dom/client';
import { flushSync } from 'react-dom';
import { TimelineEditor } from '@bench-source/components/timeline/TimelineEditor';
import '@bench-source/styles/tokens.css';
import '@bench-source/styles/base.css';
import '@bench-source/styles/dock.css';
import '@bench-source/styles/responsive.css';

const noop = () => {};
const markers = [];
const transport = Object.fromEntries('play pause toggle seek stepFrames setPlaybackRate setLoopIn setLoopOut setLoopEnabled clearLoop addMarker removeMarker'.split(' ').map(k => [k, noop]));
window.setupTimelineBench = ({ rows: count, lesson }) => {
  const makeNode = (id, kind, category, componentId) => ({
    id, position: { x: 0, y: 0 }, data: { name: id, kind, category, componentId, inputs: [], outputs: [] },
  });
  const animations = Array.from({ length: count }, (_, i) =>
    makeNode('animation-' + i, ['move_along_path', 'create', 'wait', 'fade_in'][i % 4], 'Animation'));
  const targets = animations.map((_, i) => makeNode('object-' + i, 'text', 'Geometry', 'geometry.text'));
  const path = makeNode('path', 'projectile_path', 'Physics', 'physics.projectile_path');
  let nodes = [...targets, path, ...animations];
  let edges = animations.flatMap((n, i) => [
    { id: 'target-' + i, source: targets[i].id, target: n.id, targetHandle: 'object' },
    ...(i % 4 === 0 ? [{ id: 'path-' + i, source: path.id, target: n.id, targetHandle: 'path' }] : []),
  ]);
  let events = animations.map((n, i) => ({ id: 'e-' + i, nodeId: n.id, start: i * 0.25, duration: 1, easing: 'linear' }));
  let audioTracks = [{ id: 'narration', label: 'Narration', assetId: 'spoken', start: 0, duration: 4, trimStart: 0, fadeIn: 0, fadeOut: 0, muted: false, volume: 1, kind: 'voiceover' }];
  if (lesson) {
    nodes = lesson.graph.nodes.map(n => {
      const [scope, kind] = n.componentId.split('.');
      return { ...makeNode(n.id, kind, scope === 'animation' ? 'Animation' : 'Geometry', n.componentId), position: n.position };
    });
    events = lesson.timeline;
    edges = lesson.graph.edges;
    audioTracks = lesson.scene.audioTracks ?? [];
  }
  const props = { nodes, edges, events, audioTracks, selectedNodeId: null, onPlayheadChange: noop, onChange: noop, onUpdateAudioClip: noop, onSelect: noop, onDelete: noop, onOpenAudio: noop };
  const duration = Math.max(4, ...events.map(e => e.start + e.duration), ...audioTracks.map(c => c.start + c.duration));
  const root = createRoot(document.querySelector('#root'));
  // Supply both APIs: historical checkouts use playheadTime; current leaves subscribe to the source.
  let at = 0;
  const clock = { getTime: () => at, subscribeTime: () => noop };
  function update(time) {
    at = time;
    const controls = { ...transport, clock, state: { mode: 'live', frameRate: 30, duration, playing: true, playbackRate: 1, markers, loop: { in: 0, out: duration, enabled: false } } };
    flushSync(() => root.render(React.createElement(TimelineEditor, { ...props, transport: controls, playheadTime: time })));
  }
  update(0);
  const chips = document.querySelectorAll('.timeline-row .timeline-clip');
  const tracks = [...document.querySelectorAll('.timeline-row .timeline-track')];
  const ruler = document.querySelector('.ruler-track');
  const rowScroller = document.querySelector('.timeline-rows-scroll') ?? document.querySelector('.timeline-rows');
  if (!ruler || !rowScroller || chips.length !== events.length + audioTracks.length || tracks.length !== chips.length
    || !chips[0].textContent.includes(events[0].nodeId)) throw Error('Fixture did not fully mount');
  // Both geometries are supported: old per-row markers, or a single rows overlay.
  const shared = document.querySelector('.timeline-playhead-overlay .timeline-playhead');
  const marker = track => track.querySelector('.timeline-playhead') ?? shared;
  const sampled = [ruler, tracks[Math.floor(tracks.length / 2)], tracks.at(-1)].map(track => [track, marker(track)]);
  function check(time) {
    for (const [track, line] of sampled) {
      if (!line) throw Error('Playhead missing');
      const width = track.clientWidth;
      const expected = track.getBoundingClientRect().left + track.clientLeft + width * time / duration;
      const actual = line.getBoundingClientRect().left;
      if (!(width > 0 && Math.abs(actual - expected) <= 1)) throw Error('Invalid playhead geometry: ' + JSON.stringify({ width, actual, expected, time, duration }));
    }
  }
  function verifyVisible(track) {
    const centerY = track.getBoundingClientRect().top + track.clientHeight / 2;
    const line = marker(track).getBoundingClientRect();
    const view = rowScroller.getBoundingClientRect();
    if (!(view.top <= centerY && view.bottom >= centerY && line.top <= centerY && line.bottom >= centerY)) throw Error('Playhead fails to cover visible row after scrolling');
  }
  verifyVisible(tracks[0]);
  // Measure commit and synchronous style/layout; paint and frame scheduling are not included.
  window.runTimelineBench = (ticks) => {
    let total = 0;
    for (let i = 1; i <= ticks; i++) {
      const time = duration * i / (ticks + 1);
      const started = performance.now();
      update(time);
      check(time);
      total += performance.now() - started;
    }
    rowScroller.scrollTop = rowScroller.scrollHeight;
    check(duration * ticks / (ticks + 1));
    verifyVisible(tracks.at(-1));
    rowScroller.scrollTop = 0;
    return total / ticks;
  };
};
