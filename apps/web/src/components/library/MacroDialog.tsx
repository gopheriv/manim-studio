import { useRef, useState, type FormEvent } from 'react';
import { useModalFocus } from '../../modalFocus';
import { chosenMacro, macroChoice, type MacroChoice } from '../../macros';
import { componentMapFor, useStudio } from '../../store';
import type { Macro } from '../../types';

export type MacroRequest = { nodeIds: string[]; chapterId?: string };
type Part = keyof MacroChoice;
type Item = { nodeId: string; label: string; on: boolean };

/** Chooses what a reusable block shows: parameters to set, and the ports that wires connect to. */
export function MacroDialog({ request, onDone, onClose }: {
  request: MacroRequest; onDone: (name: string, macro: Macro, save: boolean) => void; onClose: () => void;
}) {
  const nodes = useStudio((state) => state.nodes);
  const edges = useStudio((state) => state.edges);
  const components = useStudio((state) => state.components);
  const chapter = useStudio((state) => state.chapters.find((item) => item.id === request.chapterId));
  const [name, setName] = useState(chapter?.name ?? 'My block');
  const [save, setSave] = useState(!chapter?.macro);
  const [choice, setChoice] = useState(() => macroChoice(new Set(request.nodeIds), nodes, edges, componentMapFor(components), chapter?.macro ?? undefined));
  const form = useRef<HTMLFormElement>(null);
  useModalFocus(true, form, onClose, true);
  const change = (part: Part, index: number, patch: Partial<Item>) => setChoice((current) => ({
    ...current, [part]: (current[part] as Item[]).map((item, at) => at === index ? { ...item, ...patch } : item),
  }));
  const row = (part: Part, item: Item, index: number, what: string) => <div key={`${item.nodeId}/${index}`} className="macro-row">
    <label><input className="check" type="checkbox" checked={item.on} onChange={(event) => change(part, index, { on: event.target.checked })} /><span className="cut">{what}</span></label>
    <input type="text" className="field" aria-label={`Label for ${what}`} maxLength={80} value={item.label} disabled={!item.on} required={item.on} onChange={(event) => change(part, index, { label: event.target.value })} />
  </div>;
  const nameOf = (id: string) => nodes.find((node) => node.id === id)?.data.name ?? 'Block';
  const portName = (id: string, side: 'inputs' | 'outputs', handle: string) => nodes.find((node) => node.id === id)?.data[side].find((port) => port.id === handle)?.label ?? handle;
  const owners = [...new Set(choice.parameters.map((item) => item.nodeId))];
  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (name.trim()) onDone(name.trim(), chosenMacro(choice, chapter?.macro?.sourceId), save);
  };
  return <div className="dialog-backdrop" onMouseDown={(event) => { if (event.target === event.currentTarget) onClose(); }}>
    <form ref={form} className="saved-graph-dialog macro-dialog" role="dialog" aria-modal="true" aria-labelledby="macro-title" onSubmit={submit}>
      <h2 id="macro-title">{chapter?.macro ? `What ${chapter.name} shows` : 'Make a reusable block'}</h2>
      <p>{request.nodeIds.length} blocks become one. Tick what can still be set or connected from outside.</p>
      <label className="dialog-field"><span>Name</span><input data-autofocus required maxLength={120} value={name} onChange={(event) => setName(event.target.value)} /></label>
      <div className="macro-parts">
        <h3>Settings</h3>
        {owners.length ? owners.map((owner) => <fieldset key={owner}><legend>{nameOf(owner)}</legend>
          {choice.parameters.map((item, index) => item.nodeId === owner && row('parameters', item, index, item.name.replaceAll('_', ' ')))}</fieldset>) : <p className="dim">These blocks have nothing to set.</p>}
        {choice.inputs.length > 0 && <><h3>Inputs</h3>{choice.inputs.map((item, index) => row('inputs', item, index, `${nameOf(item.nodeId)}: ${portName(item.nodeId, 'inputs', item.handle)}`))}</>}
        {choice.outputs.length > 0 && <><h3>Outputs</h3>{choice.outputs.map((item, index) => row('outputs', item, index, `${nameOf(item.nodeId)}: ${portName(item.nodeId, 'outputs', item.handle)}`))}</>}
      </div>
      <div className="dialog-actions">
        <label className="macro-save"><input className="check" type="checkbox" checked={save} onChange={(event) => setSave(event.target.checked)} />{chapter?.macro ? 'Save it as a new block in Blocks' : 'Save it in Blocks'}</label>
        <button type="button" className="btn" onClick={onClose}>Cancel</button>
        <button type="submit" className="btn primary">{chapter?.macro ? 'Apply' : 'Make block'}</button>
      </div>
    </form>
  </div>;
}
