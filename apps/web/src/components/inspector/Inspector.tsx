import { useEffect, useRef, useState } from 'react';
import { CircleHelp, Clock3, ExternalLink, LoaderCircle, Plus } from 'lucide-react';
import { getComponentById, useStudio } from '../../store';
import type { NodeExplanation, StudioNode, ValidationIssue } from '../../types';
import { animationGroupOwners, isTimelineAnimation } from '../../connectionValidation';
import { ParameterField } from './ParameterFields';
import { groupParameters, parameterPresentation } from '../../parameterEditing';
import { accentClass } from '../../blockVisuals';
import { BlockIcon } from '../BlockIcon';
import { compatiblePort, pendingLinkFor, showWithOptions } from '../../connectionSuggestions';

const HELP_KEY = 'manim-studio.parameter-help';

export function isHttpCitationUrl(url: string): boolean {
  const trimmed = url.trim();
  if (!trimmed) return false;
  try {
    const parsed = new URL(trimmed);
    return parsed.protocol === 'http:' || parsed.protocol === 'https:';
  } catch {
    return false;
  }
}

export function Inspector({ node, issue, onAddTimeline, canExplain, explaining, explanation, onExplain }: { node: StudioNode; issue?: ValidationIssue; onAddTimeline: () => void; canExplain: boolean; explaining: boolean; explanation: NodeExplanation | null; onExplain: () => void }) {
  const updateParameter = useStudio((state) => state.updateParameter);
  const parameterList = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!issue?.parameters?.length) return;
    const field = parameterList.current?.querySelector<HTMLElement>('.parameter-diagnostic :is(input:not([type=range]), select, textarea)');
    field?.scrollIntoView({ block: 'nearest' });
    field?.focus({ preventScroll: true });
  }, [issue]);
  const component = useStudio((state) => getComponentById(state.components, node.data.componentId));
  // A joined string keeps the selector stable between renders.
  const connected = useStudio((state) => state.edges.filter((edge) => edge.target === node.id).map((edge) => edge.targetHandle ?? '').sort().join('|'));
  const presentation = component?.presentation;
  const specs = component?.parameters ?? {};
  const groups = groupParameters(specs, presentation, node.data.parameters, new Set(connected ? connected.split('|') : []));
  const [showHelp, setShowHelp] = useState(() => {
    try { return window.localStorage.getItem(HELP_KEY) !== 'off'; } catch { return true; }
  });
  const toggleHelp = (next: boolean) => {
    setShowHelp(next);
    try { window.localStorage.setItem(HELP_KEY, next ? 'on' : 'off'); } catch { /* storage is optional */ }
  };
  // A visual block whose object is not used anywhere yet will not appear in the video: offer to animate it in.
  const unused = useStudio((state) => !state.edges.some((edge) => edge.source === node.id));
  const components = useStudio((state) => state.components);
  const addConnectedNode = useStudio((state) => state.addConnectedNode);
  const objectLink = node.data.executionBehavior === 'object' && unused ? pendingLinkFor(node, 'object', 'source') : null;
  const showWith = objectLink?.port.type === 'mobject' ? showWithOptions(components, node.data.category) : [];
  const isAnimation = isTimelineAnimation(node.data);
  const event = useStudio((state) => state.timeline.find((item) => item.nodeId === node.id));
  const groupName = useStudio((state) => {
    const owner = animationGroupOwners(state.nodes, state.edges).get(node.id);
    return state.nodes.find((candidate) => candidate.id === owner)?.data.name;
  });
  return <div className="inspector-content">
    <div className="inspector-title"><span className={`inspector-icon ${accentClass(node.data.category)}`}><BlockIcon token={presentation?.icon} category={node.data.category} size={15} /></span><div><strong>{node.data.name}</strong><small>{node.data.componentId}</small></div></div>
    <p className="inspector-description">{node.data.description}</p>
    <div className="explain-action"><button className="button button-quiet compact" disabled={!canExplain || explaining} title={canExplain ? 'Explain this block and its current values' : 'Configure an LLM provider on the API server to enable explanations'} onClick={onExplain}>{explaining ? <LoaderCircle className="spin" size={13} /> : <CircleHelp size={13} />}{explaining ? 'Explaining' : 'Explain with AI'}</button>{!canExplain && <small>LLM unavailable</small>}</div>
    {explanation && <section className="node-explanation" aria-label="AI node explanation"><p>{explanation.explanation}</p>{explanation.parameterNotes.length > 0 && <div className="explanation-notes">{explanation.parameterNotes.map((note) => <div key={note.parameter}><strong>{note.parameter.replaceAll('_', ' ')}</strong><span>{note.note}</span></div>)}</div>}{explanation.caveats.length > 0 && <ul>{explanation.caveats.map((caveat, index) => <li key={`${index}-${caveat}`}>{caveat}</li>)}</ul>}{explanation.evidence.length > 0 && <div className="explanation-sources"><span>GROUNDED IN</span>{explanation.evidence.map((item) => (
      isHttpCitationUrl(item.sourceUrl)
        ? <a key={item.recordId} href={item.sourceUrl.trim()} target="_blank" rel="noreferrer">{item.sourceTitle}<ExternalLink size={10} /></a>
        : <span key={item.recordId} className="explanation-source-text" title={item.sourceUrl}>{item.sourceTitle}</span>
    ))}</div>}</section>}
    {objectLink && showWith.length > 0 && <div className="show-with" role="group" aria-label="Show this block">
      <span>Not in the video yet. Show it with</span>
      {showWith.map((animation) => {
        const port = compatiblePort(animation, objectLink);
        return port && <button key={animation.id} type="button" className="button button-outline compact" title={`Add ${animation.name}, connect it and put it on the timeline`}
          onClick={() => addConnectedNode(animation, { x: node.position.x + 270, y: node.position.y }, { nodeId: node.id, handleId: objectLink.handleId, handleType: 'source', portId: port.id, select: false })}>{animation.name}</button>;
      })}
    </div>}
    <div className="form-section-label parameters-heading"><span>PARAMETERS</span>
      {groups.length > 0 && <label className="help-toggle"><input type="checkbox" checked={showHelp} onChange={(event) => toggleHelp(event.target.checked)} />Show help</label>}</div>
    <div ref={parameterList}>
      {groups.map(({ group, names }) => <section key={group} className="parameter-group" aria-label={`${group} parameters`}>
        {groups.length > 1 && <h4 className="parameter-group-title">{group}</h4>}
        <div className="parameter-list">{names.map((name) => <ParameterField key={`${node.id}-${name}`} name={name} spec={specs[name]}
          item={parameterPresentation(presentation, name, specs[name])} value={node.data.parameters[name] ?? specs[name].default}
          onChange={(value) => updateParameter(node.id, name, value)} highlighted={issue?.parameters?.includes(name)}
          invalid={issue?.code === 'parameter.invalid' && issue.parameters?.includes(name)} showHelp={showHelp} />)}</div>
      </section>)}
      {!groups.length && <div className="no-parameters">This block has no editable parameters.</div>}
    </div>
    <div className="form-section-label ports-heading">PORTS</div>
    <div className="port-list">{node.data.inputs.map((port) => {
      const shown = presentation?.ports.inputs[port.id];
      return <span key={`in-${port.id}`} className="port-chip" title={shown?.accepts ? `Accepts ${shown.accepts}` : undefined}><span className={`tiny-port port-${port.type}`} />{port.label}
        <small>IN · {shown?.typeLabel ?? port.type}{port.required ? ' · required' : ''}</small></span>;
    })}{node.data.outputs.map((port) => <span key={`out-${port.id}`} className="port-chip"><span className={`tiny-port port-${port.type}`} />{port.label}
      <small>OUT · {presentation?.ports.outputs[port.id]?.typeLabel ?? port.type}</small></span>)}</div>
    {isAnimation && <div className="timeline-inspector">{groupName ? <div className="timeline-event-brief"><Clock3 size={13} /> Timed by {groupName}</div> : event ? <div className="timeline-event-brief"><Clock3 size={13} /> Timeline · starts {event.start.toFixed(1)}s · {event.duration.toFixed(1)}s</div> : <button className="button button-outline full-width" onClick={onAddTimeline}><Plus size={14} /> Add to timeline</button>}</div>}
  </div>;
}
