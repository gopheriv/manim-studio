import { memo, useMemo, useState, type CSSProperties } from 'react';
import { Handle, Position, useConnection, type NodeProps } from '@xyflow/react';
import { EyeOff, Focus, Sparkles } from 'lucide-react';
import { canAnimate, useBlockActions } from '../../blockActions';
import { bypassedNodes } from '../../bypass';
import { FOLLOW_HANDLE } from '../../bindings';
import { getComponentById, useStudio } from '../../store';
import type { PortDefinition, StudioNode, StudioNodeData } from '../../types';
import { accentClass } from '../../blockVisuals';
import { blockSize, portTop } from '../../canvasLayout';
import { canLinkTo, pendingLinkFor } from '../../connectionSuggestions';
import { isTimelineAnimation } from '../../connectionValidation';
import { useLivePart, useLiveText } from '../../live/LiveContext';
import { ANIMATE } from '../../live/scene';
import { activeState } from '../../live/active';
import { wireFlow } from '../../live/wires';
import { formatSummaryValue, parameterPresentation } from '../../parameterEditing';
import { BlockDial, useBlockReadout } from './BlockDial';

/** "Animate to 2" says more than "Animate Number Tracker" on a small block. */
export function blockTitle(data: Pick<StudioNodeData, 'componentId' | 'name' | 'parameters'>): string {
  const target = Number(data.parameters.target_value);
  return data.componentId === ANIMATE && Number.isFinite(target) ? `Animate to ${String(target).replace('-', '−')}` : data.name;
}

function StudioNodeView({ id, data, selected }: NodeProps<StudioNode>) {
  const component = useStudio((state) => getComponentById(state.components, data.componentId));
  // Joined strings keep these selectors stable between renders.
  const connected = useStudio((state) => state.edges.filter((edge) => edge.target === id).map((edge) => edge.targetHandle ?? '').join('|'));
  const issues = useStudio((state) => state.nodeIssues[id]);
  // While a wire is being dragged: which block and handle it started from (a string, so cards re-render only when it changes).
  const dragging = useConnection((connection) => connection.inProgress ? `${connection.fromHandle.type}|${connection.fromHandle.nodeId}|${connection.fromHandle.id ?? ''}` : '');
  const readout = useBlockReadout(id, data);
  const left = useStudio((state) => bypassedNodes(state.nodes, state.edges).has(id));
  const setBypass = useStudio((state) => state.setBypass);
  const actions = useBlockActions();
  const [near, setNear] = useState(false);
  const edges = useLivePart((live) => live?.edges);
  const wires = useMemo(() => (edges ?? []).filter((edge) => edge.source === id || edge.target === id).map((edge) => edge.id), [edges, id]);
  // Lit while its animation runs, or while a value runs through one of its wires; marked while its object is in the picture.
  const now = useLiveText((time, live) => {
    const state = activeState(live?.active.get(id), time);
    if (live?.isHeld ? wires.some((wire) => live.heldWires.has(wire)) : state === 'runs' || wires.some((wire) => wireFlow(live?.spans.get(wire), time))) return 'hot';
    return state === 'shown' ? 'shown' : '';
  });
  const presentation = component?.presentation;
  const connectedInputs = new Set(connected ? connected.split('|') : []);
  const [fromType, fromNodeId, fromHandleId] = dragging.split('|');
  const pending = dragging && fromNodeId !== id
    ? pendingLinkFor(useStudio.getState().nodes.find((node) => node.id === fromNodeId), fromHandleId || null, fromType as 'source' | 'target') : null;
  // 'port-compatible' while a dragged wire can end on this port, 'port-dimmed' while it cannot.
  const dragClass = (port: PortDefinition, portType: 'source' | 'target') => {
    if (!dragging) return '';
    if (fromNodeId === id && fromHandleId === port.id && fromType === portType) return '';
    const free = portType === 'source' || port.multiple || !connectedInputs.has(port.id);
    return pending && free && canLinkTo(pending, port, portType) ? 'port-compatible' : 'port-dimmed';
  };
  const missing = data.inputs.filter((port) => port.required && !connectedInputs.has(port.id));
  // The block's chosen summary; without presentation, its first two parameters.
  const summary = (presentation?.summary ?? Object.keys(data.parameters).slice(0, 2)).filter((name) => name in data.parameters
    && !(Array.isArray(data.parameters[name]) && !(data.parameters[name] as unknown[]).length)).slice(0, 2);
  const { width, height } = blockSize(data);
  const problem = issues?.length && !data.proposalChange;
  const animation = isTimelineAnimation(data);
  const tint = useLivePart((live) => live?.tints.get(id));
  return (
    <article className={`studio-node ${accentClass(data.category)}${animation ? ' anim' : ''}${selected ? ' is-selected' : ''}${problem || (missing.length && !left) ? ' has-issues' : ''}${now && !left ? ` ${now}` : ''}${left ? ' is-out' : ''}`}
      onPointerEnter={() => setNear(true)} onPointerLeave={() => setNear(false)}
      style={{ width, height, ...(tint ? { '--tint': tint } : {}) } as CSSProperties}>
      <BlockDial id={id} data={data} icon={presentation?.icon} />
      <div className="node-text">
        <span className="node-title" title={data.name}>{blockTitle(data)}</span>
        <span className="node-line">
          {left ? <span>{data.bypass === 'mute' ? 'Muted' : 'Left out'}</span> : missing.length > 0 ? <span className="is-missing">{missing[0].label} missing{missing.length > 1 ? ` +${missing.length - 1}` : ''}</span>
            : readout ?? summary.map((name) => {
              const spec = component?.parameters[name] ?? { type: typeof data.parameters[name] === 'number' ? 'number' : 'text', default: undefined };
              const item = parameterPresentation(presentation, name, spec);
              const value = data.parameters[name];
              return <span className="node-param" key={name} title={item.label}><span className="visually-hidden">{item.label} </span>
                {formatSummaryValue(value, spec, item) || JSON.stringify(value)}</span>;
            })}
        </span>
      </div>
      {data.proposalChange
        ? <span className="proposal-node-label">{data.proposalChange}</span>
        : problem && <span className="node-issue-badge" role="img" aria-label={`${issues.length} problem${issues.length === 1 ? '' : 's'}`} title={issues.join('\n')}>{issues.length}</span>}
      {actions && !data.proposalChange && (near || selected) && <div className="node-tools nodrag nopan" role="group" aria-label={`${data.name} actions`}>
        {canAnimate(data) && <button type="button" className="icon mini" aria-label={`Animate ${data.name}`} title="Animate" aria-haspopup="menu"
          onClick={(event) => { const box = event.currentTarget.getBoundingClientRect(); actions.openMenu(id, { x: box.left, y: box.bottom + 4 }, 'animate'); }}><Sparkles size={13} /></button>}
        <button type="button" className={`icon mini${data.bypass === 'mute' ? ' on' : ''}`} aria-pressed={data.bypass === 'mute'} aria-label={`Mute ${data.name}`} title="Mute: leave it out of the video (Shift+M)"
          onClick={() => setBypass([id], data.bypass === 'mute' ? null : 'mute')}><EyeOff size={13} /></button>
        <button type="button" className={`icon mini${data.bypass === 'solo' ? ' on' : ''}`} aria-pressed={data.bypass === 'solo'} aria-label={`Solo ${data.name}`} title="Solo: show only this and what it needs (Shift+S)"
          onClick={() => setBypass([id], data.bypass === 'solo' ? null : 'solo')}><Focus size={13} /></button>
      </div>}
      {actions?.texMissing && component?.capabilities?.requiresTex && !left && !problem && <span className="badge warn node-tex" title="Needs LaTeX, which this renderer does not have. Choose built-in formulas to render it.">LaTeX</span>}
      {data.inputs.map((port, index) => {
        const shown = presentation?.ports.inputs[port.id];
        const absent = missing.includes(port);
        return <Handle key={port.id} id={port.id} type="target" position={Position.Left} style={{ top: portTop(index, data.inputs.length, height) }}
          className={`port port-${port.type} ${absent ? 'port-missing' : ''} ${dragClass(port, 'target')}`}
          title={[port.label, shown?.typeLabel ?? port.type, shown?.accepts && `accepts ${shown.accepts}`, absent && 'required, not connected'].filter(Boolean).join(' · ')} />;
      })}
      {/* Always there, so that a link can be drawn the moment a parameter starts to follow something. */}
      {data.executionBehavior === 'object' && <Handle id={FOLLOW_HANDLE} type="target" position={Position.Top} isConnectable={false} className={`port-fx${data.bindings ? ' on' : ''}`} />}
      {data.outputs.map((port, index) => (
        <Handle key={port.id} id={port.id} type="source" position={Position.Right} style={{ top: portTop(index, data.outputs.length, height) }}
          className={`port port-${port.type} ${dragClass(port, 'source')}`} title={`${port.label} · ${presentation?.ports.outputs[port.id]?.typeLabel ?? port.type}`} />
      ))}
    </article>
  );
}

export default memo(StudioNodeView);
