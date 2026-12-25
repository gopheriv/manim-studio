import { Unlink2 } from 'lucide-react';
import { connectable } from '../../connectionValidation';
import { useStudio } from '../../store';
import type { BlockPresentation, StudioNode } from '../../types';

/** What feeds each input, with a way to follow, cut or make the connection. */
export function InputRows({ node, presentation, onSelect }: { node: StudioNode; presentation?: BlockPresentation; onSelect: (nodeId: string) => void }) {
  const nodes = useStudio((state) => state.nodes);
  const edges = useStudio((state) => state.edges);
  const connect = useStudio((state) => state.connect);
  const removeNodes = useStudio((state) => state.removeNodes);
  return (
    <div className="rows">
      {node.data.inputs.map((port) => {
        const shown = presentation?.ports.inputs[port.id];
        const links = edges.filter((edge) => edge.target === node.id && (edge.targetHandle ?? 'object') === port.id);
        const offers = connectable(nodes, edges, node.id, port.id);
        const take = (sourceId: string) => {
          const offer = offers.find((item) => item.node.id === sourceId);
          if (offer) connect({ source: sourceId, sourceHandle: offer.sourceHandle, target: node.id, targetHandle: port.id });
        };
        const needed = port.required && !links.length;
        const accepts = shown?.accepts ?? shown?.typeLabel ?? port.type;
        return (
          <div className="row" key={port.id} role="group" aria-label={`${port.label} input`}>
            <span className="port-name" title={`Accepts ${accepts}${port.required ? ', required' : ''}`}>{port.label}</span>
            <span className="links">
              {links.map((edge) => {
                const name = nodes.find((item) => item.id === edge.source)?.data.name ?? 'Unknown block';
                return <span className="linked" key={edge.id}>
                  <button type="button" className="go cut" title={`Select ${name}`} onClick={() => onSelect(edge.source)}>{name}</button>
                  <button type="button" className="icon mini" aria-label={`Disconnect ${name} from ${port.label}`} title={`Disconnect ${name}`} onClick={() => removeNodes([], [edge.id])}><Unlink2 size={14} /></button>
                </span>;
              })}
              {offers.length === 1 && <button type="button" className={`btn offer cut${needed ? ' needed' : ''}`} onClick={() => take(offers[0].node.id)}>Connect {offers[0].node.data.name}</button>}
              {offers.length > 1 && <select className={`btn offer${needed ? ' needed' : ''}`} aria-label={`Connect a block to ${port.label}`} value="" onChange={(event) => take(event.target.value)}>
                <option value="" disabled>{links.length ? 'Connect another' : 'Connect a block'}</option>
                {offers.map((offer) => <option key={offer.node.id} value={offer.node.id}>{offer.node.data.name}</option>)}
              </select>}
              {!links.length && !offers.length && <span className="dim">{port.required ? 'Nothing to connect' : 'Optional'}</span>}
            </span>
          </div>
        );
      })}
    </div>
  );
}

/** Which blocks use this one. */
export function OutputRows({ node, presentation, onSelect }: { node: StudioNode; presentation?: BlockPresentation; onSelect: (nodeId: string) => void }) {
  const nodes = useStudio((state) => state.nodes);
  const edges = useStudio((state) => state.edges);
  return (
    <div className="rows">
      {node.data.outputs.map((port) => {
        const users = edges.filter((edge) => edge.source === node.id && (edge.sourceHandle ?? 'object') === port.id);
        return (
          <div className="row" key={port.id} role="group" aria-label={`${port.label} output`}>
            <span className="port-name" title={`Gives ${presentation?.ports.outputs[port.id]?.typeLabel ?? port.type}`}>{port.label}</span>
            <span className="links">
              {users.map((edge) => {
                const name = nodes.find((item) => item.id === edge.target)?.data.name ?? 'Unknown block';
                return <span className="linked" key={edge.id}><button type="button" className="go cut" title={`Select ${name}`} onClick={() => onSelect(edge.target)}>{name}</button></span>;
              })}
              {!users.length && <span className="dim">Not used</span>}
            </span>
          </div>
        );
      })}
    </div>
  );
}
