import { useEffect, useRef, useState } from 'react';
import { ExternalLink, LoaderCircle } from 'lucide-react';
import { blockLimits } from '../../blockLimits';
import { animationGroupOwners, isTimelineAnimation } from '../../connectionValidation';
import { compatiblePort, pendingLinkFor, showWithOptions } from '../../connectionSuggestions';
import { useLive } from '../../live/LiveContext';
import { runRange } from '../stage/StageInstruments';
import { INK } from '../../live/wires';
import type { SpokenWord } from '../../live/words';
import { groupParameters } from '../../parameterEditing';
import { canPlace } from '../../placement';
import { getComponentById, useStudio } from '../../store';
import { patchEvent, projectilePathTargets, timingOf, type EventPatch } from '../../timeline';
import type { NodeExplanation, StudioNode, ValidationIssue } from '../../types';
import { InputRows, OutputRows } from './ConnectionRows';
import { NodeParameter } from './NodeParameter';
import { PlacementRows } from './PlacementRows';
import { Section } from './Section';
import { TimingRows } from './TimingRows';

const HELP_KEY = 'manim-studio.parameter-help';
const SHUT_KEY = 'manim-studio.shut-sections';
type Part = 'timing' | 'parameters' | 'placement' | 'inputs' | 'outputs';

function read(key: string): string | null {
  try { return window.localStorage.getItem(key); } catch { return null; }
}
function write(key: string, value: string) {
  try { window.localStorage.setItem(key, value); } catch { /* storage is optional */ }
}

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

function Explanation({ value }: { value: NodeExplanation }) {
  return (
    <section className="node-explanation" aria-label="AI node explanation">
      <p>{value.explanation}</p>
      {value.parameterNotes.length > 0 && <div className="explanation-notes">{value.parameterNotes.map((note) => <div key={note.parameter}><strong>{note.parameter.replaceAll('_', ' ')}</strong><span>{note.note}</span></div>)}</div>}
      {value.caveats.length > 0 && <ul>{value.caveats.map((caveat, index) => <li key={`${index}-${caveat}`}>{caveat}</li>)}</ul>}
      {value.evidence.length > 0 && <div className="explanation-sources"><span>Sources</span>{value.evidence.map((item) => (
        isHttpCitationUrl(item.sourceUrl)
          ? <a key={item.recordId} href={item.sourceUrl.trim()} target="_blank" rel="noreferrer">{item.sourceTitle}<ExternalLink size={12} /></a>
          : <span key={item.recordId} className="explanation-source-text" title={item.sourceUrl}>{item.sourceTitle}</span>
      ))}</div>}
    </section>
  );
}

export function Inspector({ node, issue, words, texMissing, onSelect, onPreviewFrame, onAddTimeline, canExplain, explaining, explanation, onExplain }: {
  node: StudioNode; issue?: ValidationIssue; words: SpokenWord[]; texMissing: boolean;
  onSelect: (nodeId: string) => void; onPreviewFrame: () => void; onAddTimeline: () => void;
  canExplain: boolean; explaining: boolean; explanation: NodeExplanation | null; onExplain: () => void;
}) {
  const live = useLive();
  const nodes = useStudio((state) => state.nodes);
  const edges = useStudio((state) => state.edges);
  const timeline = useStudio((state) => state.timeline);
  const components = useStudio((state) => state.components);
  const setTimeline = useStudio((state) => state.setTimeline);
  const changeBlocks = useStudio((state) => state.changeBlocks);
  const addConnectedNode = useStudio((state) => state.addConnectedNode);

  const parameterList = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!issue?.parameters?.length) return;
    const field = parameterList.current?.querySelector<HTMLElement>('.parameter-diagnostic :is(input:not([type=range]):not([type=color]), select, textarea)');
    field?.scrollIntoView({ block: 'nearest' });
    field?.focus({ preventScroll: true });
  }, [issue]);

  const [shut, setShut] = useState<ReadonlySet<string>>(() => new Set((read(SHUT_KEY) ?? 'outputs').split(',')));
  const flip = (part: Part) => () => {
    const next = new Set(shut);
    if (!next.delete(part)) next.add(part);
    setShut(next);
    write(SHUT_KEY, [...next].join(','));
  };
  const [showHelp, setShowHelp] = useState(() => read(HELP_KEY) === 'on');

  const component = getComponentById(components, node.data.componentId);
  const presentation = component?.presentation;
  const specs = component?.parameters ?? {};
  // While a slider moves, the panel shows the value on the stage.
  const parameters = live?.nodes.find((item) => item.id === node.id)?.data.parameters ?? node.data.parameters;
  const connected = new Set(edges.filter((edge) => edge.target === node.id).map((edge) => edge.targetHandle ?? ''));
  const groups = groupParameters(specs, presentation, parameters, connected);

  // A handful of fields reads faster without headings between them.
  const titled = groups.length > 1 && groups.reduce((count, group) => count + group.names.length, 0) > 5;

  const limits = blockLimits(component, { texMissing, movable: canPlace(component, connected) });

  const isAnimation = isTimelineAnimation(node.data);
  const owner = animationGroupOwners(nodes, edges).get(node.id);
  const groupName = nodes.find((item) => item.id === owner)?.data.name;
  const event = groupName ? undefined : timingOf(node.id, edges, timeline);
  // A visual block whose object is not used anywhere yet will not appear in the video: offer to animate it in.
  const unused = !edges.some((edge) => edge.source === node.id);
  const objectLink = node.data.executionBehavior === 'object' && unused ? pendingLinkFor(node, 'object', 'source') : null;
  const showWith = objectLink?.port.type === 'mobject' ? showWithOptions(components, node.data.category) : [];
  const changeTiming = (patch: EventPatch, mergeKey?: string) => {
    if (event) setTimeline(patchEvent(timeline, event.id, patch), mergeKey && `${mergeKey}-${event.id}`);
  };

  return <div className="props">
    <div className="id">
      <h3 className="id-name" title={node.data.componentId}><span className="swatch" style={{ background: live?.tints.get(node.id) ?? INK }} />{node.data.name}</h3>
      <p className="dim">{node.data.description}</p>
      {limits && <p className="block-limits dim" role="note" aria-label="How this block is shown">{limits.text}{limits.needsFrame && <> <button type="button" className="link" title="Draws the scene at the time cursor with Manim" onClick={onPreviewFrame}>Preview frame</button></>}</p>}
      {objectLink && showWith.length > 0 && <div className="off" role="group" aria-label="Show this block">
        <span>Not on the timeline</span>
        <span className="off-acts">{showWith.map((animation) => {
          const port = compatiblePort(animation, objectLink);
          return port && <button key={animation.id} type="button" className="btn slim" title={`Add ${animation.name}, connect it and put it on the timeline`}
            onClick={() => addConnectedNode(animation, { x: node.position.x + 270, y: node.position.y }, { nodeId: node.id, handleId: objectLink.handleId, handleType: 'source', portId: port.id, select: false })}>{animation.name}</button>;
        })}</span>
      </div>}
      {isAnimation && !groupName && !event && <div className="off"><span>Not on the timeline</span><button type="button" className="btn slim" onClick={onAddTimeline}>Add to timeline</button></div>}
      {groupName && <p className="timeline-event-brief dim">Timed by {groupName}</p>}
      <div className="explain-action"><button type="button" className="link" disabled={!canExplain || explaining}
        title={canExplain ? 'Explain this block and its current values' : 'Set up a language model on the API server to use this'} onClick={onExplain}>
        {explaining && <LoaderCircle className="spin" size={12} />}{explaining ? 'Explaining' : 'Explain with AI'}</button>{!canExplain && <span className="dim">Needs a language model</span>}</div>
      {explanation && <Explanation value={explanation} />}
    </div>

    {event && <Section title={isAnimation ? 'Timing' : 'Appears'} open={!shut.has('timing')} onFlip={flip('timing')}>
      <TimingRows event={event} words={words} linearOnly={projectilePathTargets(nodes, edges).has(event.nodeId)} onChange={changeTiming} />
    </Section>}

    <Section title="Parameters" open={!shut.has('parameters') || Boolean(issue?.parameters?.length)} onFlip={flip('parameters')}>
      <div className="rows" ref={parameterList}>
        {groups.map(({ group, names }) => <div key={group} className="parameter-group" role="group" aria-label={`${group} parameters`}>
          {titled && <h5 className="parameter-group-title">{group}</h5>}
          {names.map((name) => <NodeParameter key={`${node.id}-${name}`} node={node} name={name} spec={specs[name]}
            range={name === 'delta' && live?.scene.secant?.id === node.id ? runRange(live.scene.secant.delta) : undefined}
            highlighted={issue?.parameters?.includes(name)}
            invalid={issue?.code === 'parameter.invalid' && issue.parameters?.includes(name)} showHelp={showHelp} />)}
        </div>)}
        {groups.length > 0
          ? <label className="help-toggle"><input className="check" type="checkbox" checked={showHelp} onChange={(change) => { setShowHelp(change.target.checked); write(HELP_KEY, change.target.checked ? 'on' : 'off'); }} />Show help</label>
          : <span className="dim">Nothing to set on this block.</span>}
      </div>
    </Section>

    {(canPlace(component, connected) || node.data.placement) && <Section title="Placement" open={!shut.has('placement') || issue?.code === 'placement.not_free'} onFlip={flip('placement')}>
      <PlacementRows key={node.id} value={node.data.placement} onChange={(placement) => changeBlocks(new Map([[node.id, { placement }]]))} />
    </Section>}

    {node.data.inputs.length > 0 && <Section title="Inputs" open={!shut.has('inputs')} onFlip={flip('inputs')}><InputRows node={node} presentation={presentation} onSelect={onSelect} /></Section>}
    {node.data.outputs.length > 0 && <Section title="Outputs" open={!shut.has('outputs')} onFlip={flip('outputs')}><OutputRows node={node} presentation={presentation} onSelect={onSelect} /></Section>}
  </div>;
}
