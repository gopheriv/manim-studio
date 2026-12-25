import { bypassedNodes } from '../bypass';
import { animationGroupOwners, isTimelineAnimation } from '../connectionValidation';
import type { StudioEdge, StudioNode, TimelineEvent } from '../types';

/** `runs`: an animation in progress. `shown`: an object that is in the picture. */
export type ActiveSpan = { start: number; end: number; state: 'runs' | 'shown' };

const INTRODUCES = new Set(['create', 'write', 'fade_in', 'grow', 'camera_fixed_in_frame', 'camera_fixed_orientation', 'motion_draw_border_then_fill', 'motion_spin_in', 'motion_grow_arrow']);
const REMOVES = new Set(['fade_out', 'uncreate', 'motion_shrink_to_center']);
/** The target takes the object's place. */
const REPLACES = new Set(['replacement_transform', 'transform_matching_tex', 'motion_fade_transform', 'motion_transform_matching_shapes']);
/** The target appears and the object stays. */
const COPIES = new Set(['motion_transform_from_copy']);
/** The target only says where to go or what to look like. */
const LOOKS_AT = new Set(['transform', 'motion_move_to_target', 'move_along_path']);

/** When each block is part of the picture, from the timeline alone, so it holds for Fast geometry and for a finished video. */
export function activeSpans(nodes: readonly StudioNode[], edges: readonly StudioEdge[], timeline: readonly TimelineEvent[]): Map<string, ActiveSpan[]> {
  const byId = new Map(nodes.map((node) => [node.id, node]));
  const out = bypassedNodes(nodes, edges);
  const inputs = new Map<string, Array<{ port: string; source: string }>>();
  for (const edge of edges) {
    if (out.has(edge.source) || !byId.has(edge.source)) continue;
    inputs.set(edge.target, [...(inputs.get(edge.target) ?? []), { port: edge.targetHandle ?? 'object', source: edge.source }]);
  }
  const members = new Map<string, string[]>();
  for (const [child, owner] of animationGroupOwners([...nodes], [...edges])) members.set(owner, [...(members.get(owner) ?? []), child]);

  const spans = new Map<string, ActiveSpan[]>();
  const add = (id: string, span: ActiveSpan) => { if (span.end > span.start) spans.set(id, [...(spans.get(id) ?? []), span]); };
  const running: Array<{ node: StudioNode; start: number; end: number }> = [];
  const collect = (id: string, start: number, end: number, seen: ReadonlySet<string>) => {
    const node = byId.get(id);
    if (!node || out.has(id) || seen.has(id)) return;
    add(id, { start, end, state: 'runs' });
    const inner = members.get(id);
    if (inner) for (const child of inner) collect(child, start, end, new Set([...seen, id]));
    else running.push({ node, start, end });
  };
  for (const event of timeline) collect(event.nodeId, event.start, event.start + event.duration, new Set());
  running.sort((left, right) => left.start - right.start);

  // Since when each object has been in the picture; what an animation uses without showing it first is there from the start.
  const since = new Map<string, number>();
  const known = new Set<string>();
  const show = (id: string, time: number) => { known.add(id); if (!since.has(id)) since.set(id, time); };
  const hide = (id: string, time: number) => {
    const start = since.get(id);
    if (start !== undefined) reveal(id, { start, end: time, state: 'shown' });
    since.delete(id);
  };
  // A group shows its members, and a block that only changes another one shows that one.
  const reveal = (id: string, span: ActiveSpan, seen: ReadonlySet<string> = new Set()) => {
    add(id, span);
    const node = byId.get(id);
    if (!node || seen.has(id)) return;
    for (const { port, source } of inputs.get(id) ?? []) {
      const taken = node.data.inputs.find((item) => item.id === port);
      if (taken?.type === 'mobject' && (taken.multiple || (node.data.componentId.startsWith('layout.') && port === 'object' && node.data.componentId !== 'layout.copy_object'))) reveal(source, span, new Set([...seen, id]));
    }
  };
  for (const { node, start, end } of running) {
    const { kind } = node.data;
    for (const { port, source } of inputs.get(node.id) ?? []) {
      if (byId.get(source) && isTimelineAnimation(byId.get(source)!.data)) continue;
      if (node.data.inputs.find((item) => item.id === port)?.type !== 'mobject') continue;
      if (port === 'object') {
        if (INTRODUCES.has(kind)) show(source, start);
        else if (!known.has(source)) show(source, 0);
        if (REMOVES.has(kind) || REPLACES.has(kind)) hide(source, end);
      } else if (port === 'target' && (REPLACES.has(kind) || COPIES.has(kind))) show(source, start);
      else if (!LOOKS_AT.has(kind) && !known.has(source)) show(source, 0);
    }
  }
  for (const id of [...since.keys()]) hide(id, Infinity);
  return spans;
}

export function activeState(spans: readonly ActiveSpan[] | undefined, time: number): ActiveSpan['state'] | '' {
  let state: ActiveSpan['state'] | '' = '';
  for (const span of spans ?? []) if (time >= span.start && time < span.end) { if (span.state === 'runs') return 'runs'; state = 'shown'; }
  return state;
}
