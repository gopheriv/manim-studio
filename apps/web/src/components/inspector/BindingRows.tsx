import { useEffect, useId, useState } from 'react';
import { Plus, X } from 'lucide-react';
import { BLOCK_PROPERTIES, expressionProblem, followBinding, isTrackerNode, likelyProperty, nextName, possibleSources, sourceNames } from '../../bindings';
import { blockSize, clearOffset } from '../../canvasLayout';
import { formatValue } from '../../live/expression';
import { useObjectNow } from '../../stage/shownFrame';
import { getComponentById, useStudio } from '../../store';
import type { BindingProperty, ParameterBinding, ParameterDefinition, StudioNode } from '../../types';
import { MenuAt, type MenuItem, type MenuPoint } from '../layout/MenuBar';
import { ColorWell } from '../stage/SelectionToolbar';
import { NumberCell } from './editors/cells';

const TRACKER = 'reactive.scalar_tracker';
const LIMIT = 8;
const part = (key: string) => key.endsWith('[0]') ? 'x' : key.endsWith('[1]') ? 'y' : '';
const partIndex = (key: string) => part(key) === 'y' ? 1 : 0;

/** The value that a parameter has of its own. */
function ownValue(node: StudioNode, key: string, spec: ParameterDefinition): unknown {
  const value = node.data.parameters[key.replace(/\[\d\]$/, '')] ?? spec.default;
  return part(key) && Array.isArray(value) ? value[partIndex(key)] : value;
}

function withOwnValue(node: StudioNode, key: string, spec: ParameterDefinition, value: unknown): Record<string, unknown> {
  const name = key.replace(/\[\d\]$/, '');
  const current = node.data.parameters[name] ?? spec.default;
  return { [name]: part(key) && Array.isArray(current) ? current.map((item, index) => index === partIndex(key) ? value : item) : value };
}

/** What a parameter can follow. For a point, a block's center gives both coordinates. */
export function BindingMenu({ node, keys, spec, label, at, onClose }: {
  node: StudioNode; keys: string[]; spec: ParameterDefinition; label: string; at: MenuPoint; onClose: () => void;
}) {
  const nodes = useStudio((state) => state.nodes);
  const edges = useStudio((state) => state.edges);
  const components = useStudio((state) => state.components);
  const changeBlocks = useStudio((state) => state.changeBlocks);
  const insertBlock = useStudio((state) => state.insertBlock);
  const now = useObjectNow(node.id, Boolean(node.data.bindings));
  const names = sourceNames(nodes);
  const free = possibleSources(node, nodes, edges);
  const trackers = free.filter(isTrackerNode);
  const blocks = free.filter((item) => !isTrackerNode(item)).slice(0, LIMIT);
  const bound = keys.filter((key) => node.data.bindings?.[key]);
  const both = keys.length > 1;
  const follow = (source: StudioNode, wanted: string[]) => changeBlocks(new Map([[node.id, {
    bindings: Object.fromEntries(wanted.map((key) => [key, followBinding(source, key, spec, ownValue(node, key, spec))])),
  }]]));
  const newTracker = (key: string) => {
    const tracker = getComponentById(components, TRACKER);
    if (!tracker) return;
    const own = ownValue(node, key, spec);
    const above = { x: node.position.x, y: node.position.y - 130 };
    const step = clearOffset([{ ...above, ...blockSize(tracker) }], nodes.map((item) => ({ ...item.position, ...blockSize(item.data) })));
    insertBlock(tracker, { x: above.x + step.x, y: above.y + step.y }, { parameters: { value: typeof own === 'number' ? own : 0 }, select: false,
      follow: (made) => ({ nodeId: node.id, bindings: { [key]: followBinding(made, key, spec, own) } }) });
  };
  const detach = () => {
    let next = node;
    for (const key of bound) {
      const value = now?.bound?.[key];
      if (value !== undefined) next = { ...next, data: { ...next.data, parameters: { ...next.data.parameters, ...withOwnValue(next, key, spec, typeof value === 'number' ? Number(value.toFixed(4)) : value) } } };
    }
    changeBlocks(new Map([[node.id, { parameters: next.data.parameters, bindings: Object.fromEntries(bound.map((key) => [key, null])) }]]));
  };
  const items: MenuItem[] = [
    ...keys.flatMap((key): MenuItem[] => [
      { heading: both ? `Tracker for ${part(key)}` : 'Tracker' },
      ...trackers.slice(0, LIMIT).map((source): MenuItem => ({ label: names.get(source.id) ?? source.data.name, run: () => follow(source, [key]) })),
      { label: 'New tracker', run: () => newTracker(key) },
    ]),
    ...(blocks.length ? [{ heading: both ? 'Center of a block' : 'Property of a block' },
      ...blocks.map((source): MenuItem => ({ label: names.get(source.id) ?? source.data.name, run: () => follow(source, keys) }))] as MenuItem[] : []),
    ...(bound.length ? [{ rule: true }, { label: 'Use a fixed value', run: detach }] as MenuItem[] : []),
  ];
  return <MenuAt at={at} items={items} label={`What ${label} follows`} onClose={onClose} />;
}

function Expression({ binding, label, value, onCommit }: { binding: ParameterBinding; label: string; value: number | string | undefined; onCommit: (expression: string) => void }) {
  const [draft, setDraft] = useState<string | null>(null);
  const problemId = useId();
  useEffect(() => { setDraft(null); }, [binding.expression]);
  const names = Object.keys(binding.sources);
  const problem = expressionProblem(draft ?? binding.expression, names);
  return <>
    <span className={`box fx-box${problem ? ' bad' : ''}`}>
      <input type="text" className="mono" aria-label={`Expression for ${label}`} aria-invalid={Boolean(problem)} aria-describedby={problem ? problemId : undefined} spellCheck={false} maxLength={200} value={draft ?? binding.expression}
        onChange={(event) => {
          const next = event.target.value;
          setDraft(next);
          if (!expressionProblem(next, names)) onCommit(next.trim());
        }} onBlur={() => { if (!problem) setDraft(null); }} />
      {typeof value === 'number' && <output className="mono fx-now" title="Its value at the time cursor">= {formatValue(value)}</output>}
      {typeof value === 'string' && <span className="swatch" style={{ background: value }} title="Its color at the time cursor" />}
    </span>
    {problem && <small id={problemId} className="parameter-error">{problem}</small>}
  </>;
}

function Bound({ node, id, spec, label, binding, value }: {
  node: StudioNode; id: string; spec: ParameterDefinition; label: string; binding: ParameterBinding; value: number | string | undefined;
}) {
  const nodes = useStudio((state) => state.nodes);
  const edges = useStudio((state) => state.edges);
  const changeBlocks = useStudio((state) => state.changeBlocks);
  const names = sourceNames(nodes);
  const free = possibleSources(node, nodes, edges);
  const save = (next: ParameterBinding, mergeKey?: string) => changeBlocks(new Map([[node.id, { bindings: { [id]: next } }]]), mergeKey);
  const entries = Object.entries(binding.sources);
  const setSource = (name: string, nodeId: string, property?: BindingProperty) => {
    const source = nodes.find((item) => item.id === nodeId);
    if (!source) return;
    save({ ...binding, sources: { ...binding.sources, [name]: { nodeId, property: isTrackerNode(source) ? 'value' : property ?? likelyProperty(id) } } });
  };
  return <div className="fx-bound">
    <Expression binding={binding} label={label} value={value} onCommit={(expression) => save({ ...binding, expression }, `fx:${node.id}:${id}`)} />
    {spec.type === 'color' && binding.colors && <div className="fx-colors">{(['0', '1'] as const).map((at, index) => <span key={at} className="box">
      <span className="dim">At {at}</span>
      <ColorWell label={`Pick the color at ${at}`} value={binding.colors![index]} onCommit={(color) => save({ ...binding, colors: index ? [binding.colors![0], color] : [color, binding.colors![1]] })} />
    </span>)}</div>}
    {entries.map(([name, source]) => {
      const from = nodes.find((item) => item.id === source.nodeId);
      const tracker = from && isTrackerNode(from);
      return <div key={name} className="fx-source">
        <code>{name}</code>
        <select aria-label={`Block that ${name} stands for`} value={source.nodeId} onChange={(event) => setSource(name, event.target.value)}>
          {!free.some((item) => item.id === source.nodeId) && <option value={source.nodeId}>{names.get(source.nodeId) ?? 'Missing block'}</option>}
          {free.map((item) => <option key={item.id} value={item.id}>{names.get(item.id)}</option>)}
        </select>
        {!tracker && <select aria-label={`Property that ${name} stands for`} value={source.property} onChange={(event) => setSource(name, source.nodeId, event.target.value as BindingProperty)}>
          {BLOCK_PROPERTIES.map(([property, title]) => <option key={property} value={property}>{title}</option>)}
        </select>}
        {entries.length > 1 && <button type="button" className="icon mini" aria-label={`Remove ${name}`} title="Remove this value" disabled={Boolean(expressionProblem(binding.expression, entries.map(([other]) => other).filter((other) => other !== name)))}
          onClick={() => save({ ...binding, sources: Object.fromEntries(entries.filter(([other]) => other !== name)) })}><X size={12} /></button>}
      </div>;
    })}
    {entries.length < LIMIT && free.length > 0 && <button type="button" className="link fx-add" onClick={() => {
      const used = new Set(entries.map(([, source]) => source.nodeId));
      setSource(nextName(entries.map(([name]) => name)), (free.find((item) => !used.has(item.id)) ?? free[0]).id);
    }}><Plus size={12} />Add a value</button>}
  </div>;
}

/** The expression of a parameter with its value now, and what each name in it stands for. */
export function BindingEditor({ node, keys, spec, label, onMenu }: {
  node: StudioNode; keys: string[]; spec: ParameterDefinition; label: string; onMenu: (key: string, at: MenuPoint) => void;
}) {
  const changeBlocks = useStudio((state) => state.changeBlocks);
  const now = useObjectNow(node.id, true);
  return <div className="fx-editor">
    {keys.map((key) => {
      const binding = node.data.bindings?.[key];
      const title = part(key) ? `${label} ${part(key)}` : label;
      if (binding) return <div key={key} className={part(key) ? 'fx-part' : undefined}>{part(key) && <span className="port-name">{part(key)}</span>}
        <Bound node={node} id={key} spec={spec} label={title} binding={binding} value={now?.bound?.[key]} /></div>;
      return <div key={key} className="fx-part"><span className="port-name">{part(key)}</span>
        <span className="fx-own"><NumberCell aria-label={title} value={ownValue(node, key, spec)} min={spec.min} max={spec.max} step={0.1} onValue={(value) => changeBlocks(new Map([[node.id, { parameters: withOwnValue(node, key, spec, value) }]]), `own:${node.id}:${key}`)} />
          <button type="button" className="parameter-tool fx" aria-haspopup="menu" aria-label={`Let ${title} follow another block`} title="Follow a tracker or another block"
            onClick={(event) => { const box = event.currentTarget.getBoundingClientRect(); onMenu(key, { x: box.left, y: box.bottom + 4 }); }}>fx</button></span></div>;
    })}
  </div>;
}
