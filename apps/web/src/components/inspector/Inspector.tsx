import { useEffect, useRef } from 'react';
import { CircleHelp, Clock3, ExternalLink, LoaderCircle, Plus, Shapes } from 'lucide-react';
import { useStudio } from '../../store';
import type { NodeExplanation, StudioNode, ValidationIssue } from '../../types';
import { animationGroupOwners, isTimelineAnimation } from '../../connectionValidation';
import { ParameterField } from './ParameterFields';

export function Inspector({ node, issue, onAddTimeline, canExplain, explaining, explanation, onExplain }: { node: StudioNode; issue?: ValidationIssue; onAddTimeline: () => void; canExplain: boolean; explaining: boolean; explanation: NodeExplanation | null; onExplain: () => void }) {
  const updateParameter = useStudio((state) => state.updateParameter);
  const parameterList = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!issue?.parameters?.length) return;
    const field = parameterList.current?.querySelector<HTMLElement>('.parameter-diagnostic input, .parameter-diagnostic select, .parameter-diagnostic textarea');
    field?.scrollIntoView({ block: 'nearest' });
    field?.focus({ preventScroll: true });
  }, [issue]);
  const component = useStudio((state) => state.components.find((item) => item.id === node.data.componentId));
  const hasFunctionInput = useStudio((state) => state.edges.some((edge) => edge.target === node.id && edge.targetHandle === 'function'));
  const parameters = Object.entries(component?.parameters ?? {}).filter(([name]) => {
    if (node.data.kind !== 'control_verify_expression') return true;
    if (name === 'expression') return !hasFunctionInput;
    if (name === 'interval') return node.data.parameters.restrict_interval === true;
    if (name === 'point' || name === 'direction') return node.data.parameters.operation === 'limit';
    return true;
  });
  const isAnimation = isTimelineAnimation(node.data);
  const event = useStudio((state) => state.timeline.find((item) => item.nodeId === node.id));
  const groupName = useStudio((state) => {
    const owner = animationGroupOwners(state.nodes, state.edges).get(node.id);
    return state.nodes.find((candidate) => candidate.id === owner)?.data.name;
  });
  return <div className="inspector-content">
    <div className="inspector-title"><span className={`inspector-icon accent-${node.data.category.toLowerCase()}`}><Shapes size={15} /></span><div><strong>{node.data.name}</strong><small>{node.data.componentId}</small></div></div>
    <p className="inspector-description">{node.data.description}</p>
    <div className="explain-action"><button className="button button-quiet compact" disabled={!canExplain || explaining} title={canExplain ? 'Explain this block and its current values' : 'Configure an LLM provider on the API server to enable explanations'} onClick={onExplain}>{explaining ? <LoaderCircle className="spin" size={13} /> : <CircleHelp size={13} />}{explaining ? 'Explaining' : 'Explain with AI'}</button>{!canExplain && <small>LLM unavailable</small>}</div>
    {explanation && <section className="node-explanation" aria-label="AI node explanation"><p>{explanation.explanation}</p>{explanation.parameterNotes.length > 0 && <div className="explanation-notes">{explanation.parameterNotes.map((note) => <div key={note.parameter}><strong>{note.parameter.replaceAll('_', ' ')}</strong><span>{note.note}</span></div>)}</div>}{explanation.caveats.length > 0 && <ul>{explanation.caveats.map((caveat, index) => <li key={`${index}-${caveat}`}>{caveat}</li>)}</ul>}{explanation.evidence.length > 0 && <div className="explanation-sources"><span>GROUNDED IN</span>{explanation.evidence.map((item) => <a key={item.recordId} href={item.sourceUrl} target="_blank" rel="noreferrer">{item.sourceTitle}<ExternalLink size={10} /></a>)}</div>}</section>}
    <div className="form-section-label">PARAMETERS</div>
    <div className="parameter-list" ref={parameterList}>
      {parameters.map(([name, spec]) => <ParameterField key={`${node.id}-${name}`} name={name} spec={spec} value={node.data.parameters[name] ?? spec.default} onChange={(value) => updateParameter(node.id, name, value)} highlighted={issue?.parameters?.includes(name)} invalid={issue?.code === 'parameter.invalid' && issue.parameters?.includes(name)} />)}
      {!parameters.length && <div className="no-parameters">This block has no editable parameters.</div>}
    </div>
    <div className="form-section-label ports-heading">PORTS</div>
    <div className="port-list">{node.data.inputs.map((port) => <span key={`in-${port.id}`} className="port-chip"><span className={`tiny-port port-${port.type}`} />{port.label}<small>IN · {port.type}</small></span>)}{node.data.outputs.map((port) => <span key={`out-${port.id}`} className="port-chip"><span className={`tiny-port port-${port.type}`} />{port.label}<small>OUT · {port.type}</small></span>)}</div>
    {isAnimation && <div className="timeline-inspector">{groupName ? <div className="timeline-event-brief"><Clock3 size={13} /> Timed by {groupName}</div> : event ? <div className="timeline-event-brief"><Clock3 size={13} /> Timeline · starts {event.start.toFixed(1)}s · {event.duration.toFixed(1)}s</div> : <button className="button button-outline full-width" onClick={onAddTimeline}><Plus size={14} /> Add to timeline</button>}</div>}
  </div>;
}
