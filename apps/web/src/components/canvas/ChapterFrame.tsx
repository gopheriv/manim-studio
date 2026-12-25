import { memo, useContext, useEffect, useRef, useState, createContext, type CSSProperties } from 'react';
import { Handle, Position, type NodeProps } from '@xyflow/react';
import { ChevronDown, Clapperboard, EyeOff, Focus, Maximize2, Package, Pencil, Ungroup } from 'lucide-react';
import { useBlockActions } from '../../blockActions';
import { MACRO_ROW, type ChapterNode } from '../../graphView';
import { macroHandle } from '../../macros';
import { useLiveText } from '../../live/LiveContext';
import { SHORTEST_PART } from '../../renderPart';
import { useStudio } from '../../store';
import type { TimeRange } from '../../types';

export const ChapterFold = createContext<(chapterId: string) => void>(() => {});
/** Renders only a chapter; null while nothing can be rendered. */
export const ChapterRender = createContext<((part: TimeRange) => void) | null>(null);

/** The frame around a chapter's blocks. Its top line fills as the chapter plays. */
function ChapterFrame({ data }: NodeProps<ChapterNode>) {
  const { chapter, number, count, folded, time } = data;
  const fold = useContext(ChapterFold);
  const render = useContext(ChapterRender);
  const updateChapter = useStudio((state) => state.updateChapter);
  const removeChapter = useStudio((state) => state.removeChapter);
  const setBypass = useStudio((state) => state.setBypass);
  // The mark that every block of the chapter has, if they all have the same.
  const mark = useStudio((state) => {
    const own = state.nodes.filter((node) => chapter.nodeIds.includes(node.id));
    const first = own[0]?.data.bypass ?? null;
    return own.every((node) => (node.data.bypass ?? null) === first) ? first : null;
  });
  const [draft, setDraft] = useState<string | null>(null);
  const actions = useBlockActions();
  const macro = chapter.macro;
  const chosen = useStudio((state) => state.selectedMacroId === chapter.id);
  const input = useRef<HTMLInputElement>(null);
  const editing = draft !== null;
  useEffect(() => { if (editing) input.current?.select(); }, [editing]);
  const played = useLiveText((at) => time ? String(Math.round(Math.min(1, Math.max(0, (at - time[0]) / Math.max(1e-6, time[1] - time[0]))) * 200) / 2) : '0');
  const current = useLiveText((at) => time && at >= time[0] && at < time[1] ? 'on' : '');
  const finish = (save: boolean) => {
    if (save && draft?.trim()) updateChapter(chapter.id, { name: draft.trim() });
    setDraft(null);
  };
  return (
    <section className={`chapter${folded ? ' fold' : ''}${current ? ' on' : ''}${macro ? ' macro' : ''}${chosen ? ' chosen' : ''}`} aria-label={macro ? `Reusable block: ${chapter.name}` : `Chapter ${number}: ${chapter.name}`} style={{ '--tint': chapter.color } as CSSProperties}>
      <span className="chapter-bar" style={{ width: `${played}%` }} />
      <div className={`chapter-head nopan${folded ? '' : ' nodrag'}`}>
        {editing
          ? <input ref={input} className="math chapter-input" aria-label="Chapter name" maxLength={80} value={draft} autoFocus
              onChange={(event) => setDraft(event.target.value)} onBlur={() => finish(true)}
              onKeyDown={(event) => {
                event.stopPropagation();
                if (event.key === 'Enter') finish(true);
                if (event.key === 'Escape') finish(false);
              }} />
          : macro && folded ? <button type="button" className="chapter-fold" aria-pressed={chosen} onDoubleClick={() => fold(chapter.id)}>
              <Package size={14} aria-hidden="true" /><span className="ch-name cut">{chapter.name}</span></button>
          : <button type="button" className="chapter-fold" aria-expanded={!folded} onClick={() => fold(chapter.id)} onDoubleClick={() => setDraft(chapter.name)}>
              <ChevronDown className="turn" size={14} aria-hidden="true" />
              {macro ? <Package size={14} aria-hidden="true" /> : <span className="ch-num">{number}</span>}
              <span className="math ch-name cut">{chapter.name}</span>
              {folded && <span className="dim">{count} block{count === 1 ? '' : 's'}</span>}
            </button>}
        <span className={`chapter-tools${mark ? ' stay' : ''}`}>
          {macro && folded && <button type="button" className="icon mini" aria-label={`Edit the inner graph of ${chapter.name}`} title="Edit inner graph" onClick={(event) => { event.stopPropagation(); fold(chapter.id); }}><Maximize2 size={12} /></button>}
          {!macro && <button type="button" className="icon mini" aria-label={`Make ${chapter.name} a reusable block`} title="Make a reusable block" onClick={() => actions?.makeMacro(chapter.nodeIds, chapter.id)}><Package size={13} /></button>}
          {time && !(macro && folded) && <button type="button" className="icon mini" aria-label={`Render ${chapter.name}`} title="Render only this chapter" disabled={!render || time[1] - time[0] < SHORTEST_PART}
            onClick={() => render?.({ start: time[0], end: time[1] })}><Clapperboard size={13} /></button>}
          <button type="button" className={`icon mini${mark === 'mute' ? ' on' : ''}`} aria-pressed={mark === 'mute'} aria-label={`Mute ${chapter.name}`} title="Mute: leave this chapter out of the video"
            onClick={() => setBypass(chapter.nodeIds, mark === 'mute' ? null : 'mute')}><EyeOff size={13} /></button>
          <button type="button" className={`icon mini${mark === 'solo' ? ' on' : ''}`} aria-pressed={mark === 'solo'} aria-label={`Solo ${chapter.name}`} title="Solo: show only this chapter and what it needs"
            onClick={() => setBypass(chapter.nodeIds, mark === 'solo' ? null : 'solo')}><Focus size={13} /></button>
          {!(macro && folded) && <><button type="button" className="icon mini" aria-label={`Rename ${chapter.name}`} title="Rename" onClick={() => setDraft(chapter.name)}><Pencil size={12} /></button>
          <button type="button" className="icon mini" aria-label={`Ungroup ${chapter.name}`} title="Ungroup. The blocks stay" onClick={() => removeChapter(chapter.id)}><Ungroup size={13} /></button></>}
        </span>
        {time && !(macro && folded) && <span className="mono dim chapter-time">{time[0].toFixed(2)}–{time[1].toFixed(2)} s</span>}
      </div>
      {folded && <>
        <Handle id="in" type="target" position={Position.Left} isConnectable={false} className="port" />
        <Handle id="out" type="source" position={Position.Right} isConnectable={false} className="port" />
        {macro?.inputs.map((port, index) => <span key={macroHandle('in', port)} className="macro-port" style={{ top: 28 + index * MACRO_ROW }}>
          <Handle id={macroHandle('in', port)} type="target" position={Position.Left} className="port" title={port.label} /><span className="cut">{port.label}</span></span>)}
        {macro?.outputs.map((port, index) => <span key={macroHandle('out', port)} className="macro-port out" style={{ top: 28 + index * MACRO_ROW }}>
          <span className="cut">{port.label}</span><Handle id={macroHandle('out', port)} type="source" position={Position.Right} className="port" title={port.label} /></span>)}
      </>}
    </section>
  );
}

export default memo(ChapterFrame);
