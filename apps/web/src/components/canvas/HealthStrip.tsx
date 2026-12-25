import { useState } from 'react';
import { Check, ChevronLeft, ChevronRight, CircleAlert, Info, TriangleAlert } from 'lucide-react';
import type { HealthFix, HealthItem } from '../../sceneHealth';

const MARKS = { bad: CircleAlert, warn: TriangleAlert, note: Info };

/** What stands between this scene and the video its author expects, one point at a time, each with its fix. */
export function HealthStrip({ items, onSelect, onFix }: { items: HealthItem[]; onSelect: (nodeId: string) => void; onFix: (fix: HealthFix) => void }) {
  const [at, setAt] = useState(0);
  const index = Math.min(at, items.length - 1);
  const item = items[index];
  // The row stays when there is nothing to say, so the graph and stage do not jump each time a problem comes or goes.
  if (!item) return <section className="health is-good" aria-label="Scene check"><Check className="health-mark" size={14} aria-hidden="true" /><span className="dim">No problems found</span></section>;
  const Mark = MARKS[item.level];
  const step = (by: number) => setAt((index + by + items.length) % items.length);
  return (
    <section className={`health is-${item.level}`} aria-label="Scene check">
      {items.length > 1 && <span className="health-pager">
        <button type="button" className="icon mini" aria-label="Previous point" onClick={() => step(-1)}><ChevronLeft size={14} /></button>
        <span className="mono">{index + 1}/{items.length}</span>
        <button type="button" className="icon mini" aria-label="Next point" onClick={() => step(1)}><ChevronRight size={14} /></button>
      </span>}
      <Mark className="health-mark" size={14} aria-hidden="true" />
      {item.nodeId
        ? <button type="button" className="health-text cut" title={`${item.text} Click to select the block.`} onClick={() => onSelect(item.nodeId!)}>{item.text}</button>
        : <span className="health-text cut" title={item.text}>{item.text}</span>}
      {item.fixes.map(({ label, fix }) => <button key={label} type="button" className="btn slim" onClick={() => onFix(fix)}>{label}</button>)}
    </section>
  );
}
