import { useId, useMemo, type CSSProperties } from 'react';
import { Plus, X } from 'lucide-react';
import { formatValue, parseExpression, splitDefinition, type Env } from '../../live/expression';
import { useLive, useLiveText, type Live } from '../../live/LiveContext';
import { SECANT, trace, tracePosition } from '../../live/scene';
import type { LiveExpression } from '../../live/useLiveExpressions';
import { INK } from '../../live/wires';
import { LiveRange } from './LiveRange';
import { clampRun, runRange } from './StageInstruments';

const names = (live: Live) => [...live.scene.trackers.map((tracker) => tracker.symbol), ...(live.scene.secant ? ['h'] : [])];

function envAt(live: Live, time: number): Env {
  return Object.fromEntries([...live.scene.trackers.map((tracker) => [tracker.symbol, live.valueAt(tracker.id, time)] as const), ['h', live.scene.secant?.delta ?? NaN] as const]);
}

function TrackerCell({ live, id, onSelect }: { live: Live; id: string; onSelect: (nodeId: string) => void }) {
  const tracker = live.scene.trackers.find((item) => item.id === id)!;
  const text = useLiveText((time) => String(Math.round(live.valueAt(id, time) * 100) / 100));
  const value = Number(text);
  return (
    <div className={`cell${id in live.held ? ' held' : ''}`} style={{ '--tint': INK } as CSSProperties}>
      <div className="cell-top">
        <button type="button" className="sym math" title={`Select ${tracker.name}`} aria-label={`Select ${tracker.name}`} onClick={() => onSelect(id)}>{tracker.symbol}</button>
        <span className="eq">=</span><span className="mono val">{formatValue(value)}</span>
      </div>
      <LiveRange label={`Hold ${tracker.symbol} at a value`} title={`Hold ${tracker.symbol} at a value`} min={tracker.lo} max={tracker.hi} step={0.01} value={value}
        onSlide={(next) => live.hold(id, next)} />
    </div>
  );
}

function RunCell({ live, onSelect }: { live: Live; onSelect: (nodeId: string) => void }) {
  const secant = live.scene.secant!;
  const run = runRange(secant.delta);
  const name = live.nodes.find((node) => node.data.componentId === SECANT)?.data.name ?? 'the secant';
  return (
    <div className="cell" style={{ '--tint': secant.color ?? INK } as CSSProperties}>
      <div className="cell-top">
        <button type="button" className="sym math" title={`Select ${name}`} aria-label={`Select ${name}`} onClick={() => onSelect(secant.id)}>h</button>
        <span className="eq">=</span><span className="mono val">{formatValue(secant.delta)}</span>
      </div>
      <LiveRange label="Run of the secant" title="Run of the secant" min={run[0]} max={run[1]} step={0.01} value={secant.delta}
        onSlide={(next) => live.slide(secant.id, 'delta', clampRun(next))} onSettle={live.settle} />
    </div>
  );
}

function ExpressionCell({ live, item, tint, onChange, onRemove }: { live: Live; item: LiveExpression; tint: string; onChange: (source: string) => void; onRemove: () => void }) {
  const hintId = useId();
  const allowed = names(live);
  const known = allowed.join(' ');
  const { body } = splitDefinition(item.source);
  const read = useMemo(() => parseExpression(body, known.split(' ').filter(Boolean), live.scene.curve ? ['f'] : []), [body, known, live.scene.curve]);
  const functions = useMemo(() => {
    const curve = live.scene.curve;
    return curve ? { f: (x: number) => curve.evaluate({ x }) } : undefined;
  }, [live.scene.curve]);
  const text = useLiveText((time) => read ? String(Math.round(read(envAt(live, time), functions) * 1000) / 1000) : '');
  const value = text ? Number(text) : NaN;
  // The line shows the value over the whole video, so holding a value must not flatten it.
  const line = useMemo(() => read ? trace((time) => read(envAt({ ...live, valueAt: (id, at) => live.motionAt(id, at) }, time), functions), live.duration || 1) : null,
    // eslint-disable-next-line react-hooks/exhaustive-deps -- `live` also changes with every held value, which this line does not show.
    [functions, live.duration, live.motionAt, live.scene, read]);
  const head = useLiveText((time) => (Math.min(1, live.duration > 0 ? time / live.duration : 0) * 100).toFixed(2));
  return (
    <div className={`cell${read ? '' : ' bad'}`} style={{ '--tint': tint } as CSSProperties}>
      <div className="cell-top">
        <input className="expr math" spellCheck={false} aria-label="Expression to watch" aria-invalid={!read} aria-describedby={read ? undefined : hintId} value={item.source} maxLength={200}
          onChange={(event) => onChange(event.target.value)} />
        {read ? <><span className="eq">=</span><span className="mono val">{formatValue(value)}</span></>
          : <span className="val-bad" id={hintId}>Use {[...allowed, ...(live.scene.curve ? ['f( )'] : [])].join(', ')}</span>}
        <button type="button" className="icon mini drop" aria-label={`Remove ${item.source || 'expression'}`} title="Remove" onClick={onRemove}><X size={14} /></button>
      </div>
      {line && <div className="trace" aria-hidden="true">
        <svg viewBox="0 0 100 24" preserveAspectRatio="none"><path d={line.path || 'M0 12H100'} /></svg>
        <span className="now-line" style={{ left: `${head}%` }} />
        <span className="now-dot" style={{ left: `${head}%`, top: `${(tracePosition(line, value) / 24) * 100}%` }} />
      </div>}
    </div>
  );
}

/** Live values under the stage: drag a tracker to hold it, and watch any expression made of them. */
export function LiveStrip({ expressions, full, onChange, onSelect }: {
  expressions: LiveExpression[]; full: boolean; onChange: (next: LiveExpression[]) => void; onSelect: (nodeId: string) => void;
}) {
  const live = useLive();
  // Without a tracker nothing here changes with time.
  if (!live || (!live.scene.trackers.length && !live.scene.secant && !expressions.length)) return null;
  const { scene } = live;
  const first = scene.trackers[0]?.symbol ?? '0';
  return (
    <section className="strip" aria-label="Live values">
      {scene.trackers.map((tracker) => <TrackerCell key={tracker.id} live={live} id={tracker.id} onSelect={onSelect} />)}
      {scene.secant && <RunCell live={live} onSelect={onSelect} />}
      {expressions.map((item) => (
        <ExpressionCell key={item.id} live={live} item={item}
          tint={(/slope|h/.test(item.source) ? scene.secant?.color : scene.curve?.color) ?? INK}
          onChange={(source) => onChange(expressions.map((other) => other.id === item.id ? { ...other, source } : other))}
          onRemove={() => onChange(expressions.filter((other) => other.id !== item.id))} />
      ))}
      <button type="button" className="add-cell" aria-label="Add an expression" title={full ? 'Eight expressions is the most' : 'Add an expression'} disabled={full}
        onClick={() => onChange([...expressions, { id: crypto.randomUUID(), source: scene.curve ? `f(${first})` : `2*${first}` }])}><Plus size={16} /></button>
    </section>
  );
}
