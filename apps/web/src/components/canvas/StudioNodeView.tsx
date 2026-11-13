import { memo } from 'react';
import { Handle, Position, type NodeProps } from '@xyflow/react';
import { ArrowRight, Braces, Camera, Circle, Code2, Dot, FunctionSquare, GitBranch, Shapes, Sparkles, Type } from 'lucide-react';
import type { StudioNode } from '../../types';

const categoryIcon: Record<string, typeof Circle> = {
  Geometry: Shapes,
  Graphs: FunctionSquare,
  Text: Type,
  Algebra: Braces,
  Physics: ArrowRight,
  Scene: Camera,
  Animation: Sparkles,
  Control: GitBranch,
};

function StudioNodeView({ data, selected }: NodeProps<StudioNode>) {
  const Icon = categoryIcon[data.category] ?? Dot;
  const parameters = Object.entries(data.parameters).slice(0, 2);
  // Port labels are absolutely positioned rows starting at 60px; keep parameter values below them.
  const portRows = Math.max(data.inputs.length, data.outputs.length);
  return (
    <article className={`studio-node ${selected ? 'is-selected' : ''}`}>
      <div className={`node-accent accent-${data.category.toLowerCase()}`} />
      {data.inputs.map((port, index) => (
        <Handle key={port.id} id={port.id} type="target" position={Position.Left}
          style={{ top: `${Math.max(42, 60 + index * 22)}px` }}
          className={`port port-${port.type}`} title={`${port.label} · ${port.type}`} />
      ))}
      <header className="node-title-row">
        <span className={`node-icon accent-${data.category.toLowerCase()}`}><Icon size={14} /></span>
        <span className="node-title">{data.name}</span>
        {data.proposalChange
          ? <span className="proposal-node-label">{data.proposalChange}</span>
          : <span className="node-dots">•••</span>}
      </header>
      <div className="node-subtitle">{data.category} <span>·</span> {data.componentId}</div>
      {parameters.length > 0 && <div className="node-params" style={portRows ? { marginTop: portRows * 22 - 2 } : undefined}>
        {parameters.map(([key, value]) => (
          <div className="node-param" key={key}><span>{key.replaceAll('_', ' ')}</span><b>{typeof value === 'string' ? value : JSON.stringify(value)}</b></div>
        ))}
      </div>}
      {data.inputs.map((port) => <div key={`in-${port.id}`} className="port-label input-label" style={{ top: `${Math.max(42, 60 + data.inputs.indexOf(port) * 22)}px` }}>{port.label}</div>)}
      {data.outputs.map((port, index) => (
        <Handle key={port.id} id={port.id} type="source" position={Position.Right}
          style={{ top: `${Math.max(42, 60 + index * 22)}px` }}
          className={`port port-${port.type}`} title={`${port.label} · ${port.type}`} />
      ))}
      {data.outputs.map((port, index) => <div key={`out-${port.id}`} className="port-label output-label" style={{ top: `${Math.max(42, 60 + index * 22)}px` }}>{port.type}</div>)}
      <span className="node-engine"><Code2 size={10} /> ManimCE</span>
    </article>
  );
}

export default memo(StudioNodeView);
