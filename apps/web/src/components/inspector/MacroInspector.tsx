import { useEffect, useState } from 'react';
import { useBlockActions } from '../../blockActions';
import { getComponentById, useStudio } from '../../store';
import type { Chapter, MacroPort } from '../../types';
import { NodeParameter } from './NodeParameter';
import { Section } from './Section';

/** A reusable block's own settings. Each one is a parameter of a block inside it. */
export function MacroInspector({ chapter, onSelect }: { chapter: Chapter; onSelect: (nodeId: string) => void }) {
  const nodes = useStudio((state) => state.nodes);
  const edges = useStudio((state) => state.edges);
  const components = useStudio((state) => state.components);
  const folded = useStudio((state) => state.folded.has(chapter.id));
  const setFolded = useStudio((state) => state.setFolded);
  const updateChapter = useStudio((state) => state.updateChapter);
  const openMacro = useStudio((state) => state.openMacro);
  const actions = useBlockActions();
  const [name, setName] = useState(chapter.name);
  useEffect(() => { setName(chapter.name); }, [chapter.name]);
  const macro = chapter.macro!;
  const flip = () => setFolded((current) => { const next = new Set(current); if (!next.delete(chapter.id)) next.add(chapter.id); return next; });
  const port = (item: MacroPort, side: 'in' | 'out') => {
    const wires = edges.filter((edge) => side === 'in' ? edge.target === item.nodeId && (edge.targetHandle ?? 'object') === item.handle
      : edge.source === item.nodeId && (edge.sourceHandle ?? 'object') === item.handle && !chapter.nodeIds.includes(edge.target));
    const others = wires.flatMap((edge) => nodes.find((node) => node.id === (side === 'in' ? edge.source : edge.target)) ?? []);
    return <div key={`${item.nodeId}/${item.handle}`} className="row"><span className="port-name">{item.label}</span>
      <span className="links">{others.length ? others.map((node) => <button key={node.id} type="button" className="go cut" onClick={() => onSelect(node.id)}>{node.data.name}</button>) : <span className="dim">Not connected</span>}</span></div>;
  };
  return <div className="props">
    <div className="id">
      <h3 className="id-name"><span className="swatch" style={{ background: chapter.color }} />{chapter.name}</h3>
      <p className="dim">Reusable block made of {chapter.nodeIds.length} block{chapter.nodeIds.length === 1 ? '' : 's'}.</p>
      <div className="macro-acts">
        <button type="button" className="btn slim" aria-pressed={!folded} onClick={flip}>{folded ? 'Edit inner graph' : 'Close inner graph'}</button>
        <button type="button" className="btn slim" onClick={() => actions?.makeMacro(chapter.nodeIds, chapter.id)}>Choose what it shows</button>
      </div>
    </div>
    <Section title="Settings" open>
      <div className="rows">
        <div className="parameter-field"><label className="port-name" htmlFor="macro-name">Name</label>
          <input id="macro-name" type="text" maxLength={120} value={name} onChange={(event) => setName(event.target.value)}
            onBlur={() => { if (name.trim()) updateChapter(chapter.id, { name }); else setName(chapter.name); }} onKeyDown={(event) => { if (event.key === 'Enter') event.currentTarget.blur(); }} /></div>
        {macro.parameters.map((item) => {
          const node = nodes.find((entry) => entry.id === item.nodeId);
          const spec = getComponentById(components, node?.data.componentId ?? '')?.parameters[item.name];
          return node && spec && <NodeParameter key={`${item.nodeId}-${item.name}`} node={node} name={item.name} spec={item.default === undefined ? spec : { ...spec, default: item.default }} label={item.label} />;
        })}
      </div>
    </Section>
    {macro.inputs.length > 0 && <Section title="Inputs" open><div className="rows">{macro.inputs.map((item) => port(item, 'in'))}</div></Section>}
    {macro.outputs.length > 0 && <Section title="Outputs" open><div className="rows">{macro.outputs.map((item) => port(item, 'out'))}</div></Section>}
    <div className="macro-end"><button type="button" className="link" onClick={() => openMacro(chapter.id)}>Turn back into a chapter</button></div>
  </div>;
}
