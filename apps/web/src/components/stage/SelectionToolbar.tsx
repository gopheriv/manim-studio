import { useEffect, useRef, useState } from 'react';
import { ArrowLeftToLine, ChevronDown, Trash2, Workflow } from 'lucide-react';
import { canAnimate, useBlockActions } from '../../blockActions';
import type { StudioNode } from '../../types';

/** The browser's colour picker reports every step; the project gets one undo step when it closes. */
export function ColorWell({ label, value, onCommit }: { label: string; value: string; onCommit: (value: string) => void }) {
  const input = useRef<HTMLInputElement>(null);
  const [draft, setDraft] = useState<string | null>(null);
  const commit = useRef(onCommit);
  useEffect(() => { commit.current = onCommit; }, [onCommit]);
  useEffect(() => {
    const element = input.current;
    const done = () => { if (element) { commit.current(element.value); setDraft(null); } };
    element?.addEventListener('change', done);
    return () => element?.removeEventListener('change', done);
  }, []);
  return <span className="well-chip" style={{ background: draft ?? value }}>
    <input ref={input} type="color" aria-label={label} value={draft ?? value} onChange={(event) => setDraft(event.target.value)} />
  </span>;
}

/** What can be done with the selected object, over the stage. */
export function SelectionToolbar({ node, start, showGraph, onColor, onSeek, onShowInGraph, onDelete }: {
  node: StudioNode;
  /** When its first animation begins, or null when it is not on the timeline. */
  start: number | null;
  showGraph: boolean;
  onColor: (color: string) => void;
  onSeek: (time: number) => void;
  onShowInGraph: () => void;
  onDelete: () => void;
}) {
  const color = node.data.parameters.color;
  const actions = useBlockActions();
  return (
    <div className="tag" role="toolbar" aria-label="Selected object">
      {typeof color === 'string' && /^#[0-9a-f]{6}$/i.test(color) && <ColorWell label="Object color" value={color} onCommit={onColor} />}
      <span className="tag-name cut">{node.data.name}</span>
      {actions && canAnimate(node.data) && <button type="button" className="btn slim tag-animate" aria-haspopup="menu"
        onClick={(event) => { const box = event.currentTarget.getBoundingClientRect(); actions.openMenu(node.id, { x: box.left, y: box.bottom + 4 }, 'animate'); }}>Animate<ChevronDown size={14} aria-hidden="true" /></button>}
      <button type="button" className="icon mini" aria-label="Go to where it starts" title={start === null ? 'Not on the timeline' : 'Go to where it starts'}
        disabled={start === null} onClick={() => { if (start !== null) onSeek(start); }}><ArrowLeftToLine size={14} /></button>
      {showGraph && <button type="button" className="icon mini" aria-label="Show in graph" title="Show in graph" onClick={onShowInGraph}><Workflow size={14} /></button>}
      <button type="button" className="icon mini" aria-label="Delete object" title="Delete (Del)" onClick={onDelete}><Trash2 size={14} /></button>
    </div>
  );
}
