import { memo } from 'react';
import { Handle, Position, useConnection, type NodeProps } from '@xyflow/react';
import { Code2 } from 'lucide-react';
import { getComponentById, useStudio } from '../../store';
import type { PortDefinition, StudioNode } from '../../types';
import { accentClass } from '../../blockVisuals';
import { BlockIcon } from '../BlockIcon';
import { formatSummaryValue, parameterPresentation } from '../../parameterEditing';
import { canLinkTo, pendingLinkFor } from '../../connectionSuggestions';

const portTop = (index: number) => `${Math.max(42, 60 + index * 22)}px`;

function StudioNodeView({ id, data, selected }: NodeProps<StudioNode>) {
  const component = useStudio((state) => getComponentById(state.components, data.componentId));
  // Joined strings keep these selectors stable between renders.
  const connected = useStudio((state) => state.edges.filter((edge) => edge.target === id).map((edge) => edge.targetHandle ?? '').join('|'));
  const issues = useStudio((state) => state.nodeIssues[id]);
  // While a wire is being dragged: which block and handle it started from (a string, so cards re-render only when it changes).
  const dragging = useConnection((connection) => connection.inProgress ? `${connection.fromHandle.type}|${connection.fromHandle.nodeId}|${connection.fromHandle.id ?? ''}` : '');
  const presentation = component?.presentation;
  const accent = accentClass(data.category);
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
  // The block's chosen summary; without presentation, its first two parameters as before.
  const summary = (presentation?.summary ?? Object.keys(data.parameters).slice(0, 2)).filter((name) => name in data.parameters);
  // Port labels are absolutely positioned rows starting at 60px; keep parameter values below them.
  const portRows = Math.max(data.inputs.length, data.outputs.length);
  return (
    <article className={`studio-node ${selected ? 'is-selected' : ''} ${issues?.length && !data.proposalChange ? 'has-issues' : ''}`}>
      <div className={`node-accent ${accent}`} />
      {data.inputs.map((port, index) => {
        const shown = presentation?.ports.inputs[port.id];
        const missing = port.required && !connectedInputs.has(port.id);
        return <Handle key={port.id} id={port.id} type="target" position={Position.Left} style={{ top: portTop(index) }}
          className={`port port-${port.type} ${missing ? 'port-missing' : ''} ${dragClass(port, 'target')}`}
          title={[port.label, shown?.typeLabel ?? port.type, shown?.accepts && `accepts ${shown.accepts}`, missing && 'required, not connected'].filter(Boolean).join(' · ')} />;
      })}
      <header className="node-title-row">
        <span className={`node-icon ${accent}`}><BlockIcon token={presentation?.icon} category={data.category} size={14} /></span>
        <span className="node-title">{data.name}</span>
        {data.proposalChange
          ? <span className="proposal-node-label">{data.proposalChange}</span>
          : issues?.length
            ? <span className="node-issue-badge" role="img" aria-label={`${issues.length} problem${issues.length === 1 ? '' : 's'}`} title={issues.join('\n')}>{issues.length}</span>
            : <span className="node-dots">•••</span>}
      </header>
      <div className="node-subtitle">{data.category} <span>·</span> {data.componentId}</div>
      {summary.length > 0 && <div className="node-params" style={portRows ? { marginTop: portRows * 22 - 2 } : undefined}>
        {summary.map((name) => {
          const spec = component?.parameters[name] ?? { type: typeof data.parameters[name] === 'number' ? 'number' : 'text', default: undefined };
          const item = parameterPresentation(presentation, name, spec);
          const value = data.parameters[name];
          return <div className="node-param" key={name}><span>{item.label}</span>
            <b>{spec.type === 'color' && typeof value === 'string' && <i className="node-swatch" style={{ background: value }} />}
              {formatSummaryValue(value, spec, item) || JSON.stringify(value)}</b></div>;
        })}
      </div>}
      {data.inputs.map((port, index) => <div key={`in-${port.id}`} style={{ top: portTop(index) }}
        className={`port-label input-label ${port.required && !connectedInputs.has(port.id) ? 'is-missing' : ''}`}>{port.label}</div>)}
      {data.outputs.map((port, index) => (
        <Handle key={port.id} id={port.id} type="source" position={Position.Right} style={{ top: portTop(index) }}
          className={`port port-${port.type} ${dragClass(port, 'source')}`} title={`${port.label} · ${presentation?.ports.outputs[port.id]?.typeLabel ?? port.type}`} />
      ))}
      {data.outputs.map((port, index) => <div key={`out-${port.id}`} className="port-label output-label" style={{ top: portTop(index) }}>{port.label}</div>)}
      <span className="node-engine"><Code2 size={10} /> ManimCE</span>
    </article>
  );
}

export default memo(StudioNodeView);
