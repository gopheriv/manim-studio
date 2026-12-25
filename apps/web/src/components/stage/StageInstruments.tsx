import { useRef, type CSSProperties, type KeyboardEvent as ReactKeyboardEvent, type PointerEvent as ReactPointerEvent, type RefObject } from 'react';
import { usePlayheadTime } from '../../hooks/usePlayheadTime';
import { axesScale, type StageScale } from '../../live/axes';
import { formatValue } from '../../live/expression';
import type { Follower } from '../../live/followers';
import { useLive, type Live } from '../../live/LiveContext';
import type { EvaluatedScene } from '../../types';

export const SECANT_RUN = { min: 0.01, max: 5 };
const KEY_STEP = 0.05;
const clamp = (value: number, low: number, high: number) => Math.min(high, Math.max(low, value));
/** Dragging the far end across the near one would divide by zero, so the run keeps a readable minimum. */
export const clampRun = (value: number) => Math.round(clamp(value, 0.05, SECANT_RUN.max) * 100) / 100;
/** The range of the sliders for a secant's run. */
export const runRange = (delta: number): [number, number] => [0.05, Math.max(3, Math.min(SECANT_RUN.max, delta))];

type Placed = { follower: Follower; scale: StageScale; x: [number, number]; y: [number, number] };
type Note = { x: number; y: number; text: string; side: 'below' | 'above' | 'after' | 'before' };

function place(live: Live, state: EvaluatedScene, time: number): Placed[] {
  return live.followers.flatMap((follower): Placed[] => {
    const shown = state.objects.some((object) => object.nodeId === follower.id && object.visible && object.fidelity !== 'unavailable');
    const scale = shown ? axesScale(live.nodes.find((node) => node.id === follower.axesId), state.objects.find((object) => object.nodeId === follower.axesId)) : null;
    if (!scale) return [];
    const t = live.valueAt(follower.trackerId, time);
    const x: [number, number] = [t, t + follower.delta];
    const y: [number, number] = [follower.curve(x[0]), follower.curve(x[1])];
    return y.every(Number.isFinite) ? [{ follower, scale, x, y }] : [];
  });
}

/** Handles that ride on a curve, and the lines that measure the selected one. Drawn over the evaluated picture. */
export function StageInstruments({ state, selectedNodeId, onSelect }: {
  state: EvaluatedScene;
  selectedNodeId: string | null;
  onSelect?: (nodeId: string | null) => void;
}) {
  const live = useLive();
  return live && live.followers.length > 0 ? <Instruments live={live} state={state} selectedNodeId={selectedNodeId} onSelect={onSelect} /> : null;
}

function Instruments({ live, state, selectedNodeId, onSelect }: { live: Live; state: EvaluatedScene; selectedNodeId: string | null; onSelect?: (nodeId: string | null) => void }) {
  const layer = useRef<HTMLDivElement>(null);
  const time = usePlayheadTime(live.clock);
  const placed = place(live, state, time);
  const left = (scene: number) => ((scene + state.frameWidth / 2) / state.frameWidth) * 100;
  const top = (scene: number) => ((state.frameHeight / 2 - scene) / state.frameHeight) * 100;
  const selected = placed.find((item) => item.follower.id === selectedNodeId);

  let guides = '';
  const notes: Note[] = [];
  if (selected) {
    const { follower, scale, x, y } = selected;
    const [x0, x1] = x.map((value) => left(scale.toX(value)));
    const [y0, y1] = y.map((value) => top(scale.toY(value)));
    const p = (value: number) => value.toFixed(3);
    if (follower.kind === 'secant') {
      guides = `M${p(x0)} ${p(y0)}H${p(x1)}V${p(y1)}`;
      notes.push({ x: (x0 + x1) / 2, y: y0, text: `run ${formatValue(follower.delta)}`, side: y1 <= y0 ? 'below' : 'above' },
        { x: x1, y: (y0 + y1) / 2, text: `rise ${formatValue(y[1] - y[0])}`, side: 'after' });
    } else {
      const [originX, originY] = [left(scale.toX(0)), top(scale.toY(0))];
      guides = `M${p(x0)} ${p(y0)}V${p(originY)}M${p(x0)} ${p(y0)}H${p(originX)}`;
      notes.push({ x: x0, y: originY, text: formatValue(x[0]), side: 'below' }, { x: originX, y: y0, text: formatValue(y[0]), side: x[0] >= 0 ? 'before' : 'after' });
    }
  }
  return (
    <div className="instruments" ref={layer}>
      <svg className="layer" viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true"><path className="guide" d={guides || 'M0 0'} /></svg>
      {notes.map((note) => <span key={note.text + note.side} className={`note-at ${note.side}`} style={{ left: `${note.x}%`, top: `${note.y}%` }}>{note.text}</span>)}
      {placed.map((item) => <FollowerHandle key={item.follower.id} live={live} item={item} layer={layer} frameWidth={state.frameWidth}
        left={left(item.scale.toX(item.x[item.follower.kind === 'secant' ? 1 : 0]))} top={top(item.scale.toY(item.y[item.follower.kind === 'secant' ? 1 : 0]))}
        selected={item === selected} onSelect={onSelect} />)}
    </div>
  );
}

function FollowerHandle({ live, item, layer, frameWidth, left, top, selected, onSelect }: {
  live: Live; item: Placed; layer: RefObject<HTMLDivElement | null>; frameWidth: number; left: number; top: number; selected: boolean; onSelect?: (nodeId: string | null) => void;
}) {
  const { follower, scale, x } = item;
  const secant = follower.kind === 'secant';
  const dragging = useRef<number | null>(null);
  const name = secant ? `Change the run of ${follower.name}` : `Move ${follower.name} along the curve`;
  const move = (value: number) => {
    if (secant) live.slide(follower.id, 'delta', clampRun(value));
    else live.hold(follower.trackerId, clamp(value, follower.lo, follower.hi));
  };
  const finish = (event: ReactPointerEvent<HTMLButtonElement>) => {
    if (dragging.current !== event.pointerId) return;
    dragging.current = null;
    if (secant) live.settle();
  };
  return (
    <button type="button" className={`handle${secant ? ' far' : ''}`} aria-label={name} title={name} aria-pressed={selected}
      style={{ left: `${left}%`, top: `${top}%`, '--tint': follower.color ?? 'var(--ivory)' } as CSSProperties}
      onClick={() => onSelect?.(follower.id)}
      onPointerDown={(event) => {
        if (event.button !== 0) return;
        event.stopPropagation();
        event.currentTarget.setPointerCapture(event.pointerId);
        dragging.current = event.pointerId;
        onSelect?.(follower.id);
      }}
      onPointerMove={(event) => {
        const box = layer.current?.getBoundingClientRect();
        if (dragging.current !== event.pointerId || !box || !(box.width > 0)) return;
        const value = scale.fromX(((event.clientX - box.left) / box.width - 0.5) * frameWidth);
        move(secant ? value - x[0] : value);
      }}
      onPointerUp={finish} onLostPointerCapture={finish}
      onKeyDown={(event: ReactKeyboardEvent<HTMLButtonElement>) => {
        const step = event.key === 'ArrowRight' ? KEY_STEP : event.key === 'ArrowLeft' ? -KEY_STEP : 0;
        if (!step) return;
        event.preventDefault();
        event.stopPropagation();
        move((secant ? follower.delta : x[0]) + step);
      }}
      onKeyUp={(event) => { if (secant && event.key.startsWith('Arrow')) live.settle(); }} />
  );
}
