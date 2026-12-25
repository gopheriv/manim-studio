import { Suspense, useRef } from 'react';
import { LoaderCircle, Plus, SendHorizontal } from 'lucide-react';
import { lazyPanel } from '../../lazyPanel';
import { browserWorkspace } from '../../api';
import type { useAiOrchestration } from '../../hooks/useAiOrchestration';
import { sameSceneRevision } from '../../sceneRevision';
import type { ComponentDefinition, HealthStatus, ProjectGraph, TimelineEvent, ValidationIssue } from '../../types';

const PipelineRunPanel = lazyPanel(() => import('../pipeline/PipelineRunPanel'));
const ProposalReview = lazyPanel(() => import('../proposals/ProposalReview'));

const IDEAS = ['Graph a parabola and move a dot along it', 'Show a tangent line sliding along a curve', 'Add a pendulum that swings with gravity'];

export type Assistant = ReturnType<typeof useAiOrchestration>;

/** Describe a change, look at what is proposed, then apply or reject it. */
export function AskDrawer({ ai, currentGraph, timeline, components, canCommit, canRenderFinal, health, onFocusIssue, onRenderApprovedFinal, onAddComponent }: {
  ai: Assistant;
  currentGraph: ProjectGraph;
  timeline: TimelineEvent[];
  components: ComponentDefinition[];
  /** Applying and saving in one step needs a saved project without other changes. */
  canCommit: boolean;
  canRenderFinal: boolean;
  health: HealthStatus | undefined;
  onFocusIssue: (issue: ValidationIssue) => void;
  onRenderApprovedFinal: () => void;
  onAddComponent: (id: string) => void;
}) {
  const input = useRef<HTMLTextAreaElement>(null);
  const { pipelineRun, proposal, proposalDecision, assistantResults: results } = ai;
  const query = ai.assistantQuery;
  const enabled = Boolean(health?.llmConfigured);
  const working = ai.assistantGenerating || ai.assistantRepairing || proposalDecision !== null;
  const canManageIndex = !browserWorkspace().hosted;
  const quiet = !pipelineRun && !proposal && !results.length && !working;
  const send = () => {
    if (!query.trim() || working || ai.assistantLoading) return;
    if (enabled) void ai.generateGraph();
    else void ai.runSearch();
  };

  return (
    <div className="talk">
      <div className="msgs">
        <p className="dim">Describe a change. It is shown to you before it is applied.</p>
        {!enabled && <p className="dim">No language model is set up on the API server, so only finding blocks works. Set up OpenAI, the Codex CLI or a local Ollama model there to get proposals.</p>}

        {pipelineRun && <Suspense fallback={<p className="dim" role="status">Loading the run</p>}>
          <PipelineRunPanel run={pipelineRun} onCancel={ai.cancelPipeline} canRenderFinal={canRenderFinal}
            onFocusNode={(nodeId, message) => onFocusIssue({ code: 'pipeline.focus', message, nodeId })}
            onRenderFinal={ai.approvedPipeline ? onRenderApprovedFinal : undefined} />
        </Suspense>}

        {proposal && <Suspense fallback={<p className="dim" role="status">Loading the proposal</p>}>
          <ProposalReview key={proposal.review.runId ?? proposal.review.ir_digest} proposal={proposal.review} baseGraph={currentGraph} baseTimeline={timeline} components={components}
            stale={!sameSceneRevision(proposal.identity, ai.proposalIdentity)} applying={proposalDecision === 'apply'} rejecting={proposalDecision === 'reject'} repairing={ai.assistantRepairing}
            onApply={(candidateJobId) => void ai.applyProposal(false, candidateJobId)}
            onCommit={canCommit ? (candidateJobId) => void ai.applyProposal(true, candidateJobId) : undefined}
            onReject={() => void ai.rejectProposal()} onRepair={(index) => void ai.repairProposalCandidate(index)} />
        </Suspense>}

        {working && !pipelineRun && <p className="dim working" role="status"><LoaderCircle className="spin" size={14} aria-hidden="true" />Preparing the change</p>}
        {ai.canCancelDirectProposal && <button type="button" className="btn" onClick={() => ai.stopPendingProposal('cancelled')}>Cancel proposal</button>}

        {results.length > 0 && <div className="search-results" role="group" aria-label="Blocks found">
          {results.map((result) => {
            const source = result.evidence[0];
            return <button type="button" className="found" key={result.component.id} title={source ? `Source: ${source.sourceTitle}, ${source.sourceVersion}` : undefined} onClick={() => onAddComponent(result.component.id)}>
              <span className="grow"><strong>{result.component.name}</strong><span className="dim">{result.component.description}</span>
                {result.matchKind === 'dependency' && <span className="dim">An input it needs</span>}{result.matchKind === 'companion' && <span className="dim">Goes with it</span>}</span>
              <Plus size={14} aria-hidden="true" />
            </button>;
          })}
        </div>}

        {quiet && <div className="tips">{IDEAS.map((idea) => (
          <button key={idea} type="button" className="tip" onClick={() => { ai.setAssistantQuery(idea); input.current?.focus(); }}>{idea}</button>
        ))}</div>}

        <details className="ask-about">
          <summary>What is sent, and the search index</summary>
          {enabled && <p className="dim">Your text, the graph, the timeline and matching documentation go to {health?.llmModel ? `${health.llmModel}${health.reasoningEffort ? ` (${health.reasoningEffort} reasoning)` : ''}${health.llmModelVerified === false ? ', which has not been verified' : ''}` : 'the language model'}. Create animation also sends preview frames, unless the server has that turned off.</p>}
          {health?.semanticRetrievalConfigured && <p className="dim">Finding blocks sends your text to the embedding provider.</p>}
          {canManageIndex && <span className="ask-acts">
            {health?.semanticRetrievalConfigured && <button type="button" className="btn slim" disabled={ai.assistantReindexing} onClick={() => void ai.reindexKnowledge(false)}>Build search index</button>}
            <button type="button" className="btn slim" disabled={ai.assistantReindexing} onClick={() => void ai.reindexKnowledge(true)}>{ai.assistantReindexing ? 'Fetching docs' : 'Refresh Manim docs'}</button>
          </span>}
        </details>
      </div>
      <form className="find ask-form" onSubmit={(event) => { event.preventDefault(); send(); }}>
        <span className="box">
          <textarea ref={input} rows={2} value={query} aria-label="Describe a change" placeholder="Describe a change" onChange={(event) => ai.setAssistantQuery(event.target.value)}
            onKeyDown={(event) => { if (event.key === 'Enter' && !event.shiftKey && !event.ctrlKey && !event.metaKey && !event.nativeEvent.isComposing) { event.preventDefault(); send(); } }} />
          <button type="submit" className="icon mini" aria-label="Propose the change" title={enabled ? 'Propose the change (Enter)' : 'Needs a language model on the API server'} disabled={!enabled || working || !query.trim()}><SendHorizontal size={14} /></button>
        </span>
        <span className="ask-acts">
          <button type="button" className="btn slim" title="Plans, builds, checks and previews a whole animation" disabled={!enabled || working || query.trim().length < 5} onClick={() => void ai.createAnimation()}>Create animation</button>
          <button type="button" className="btn slim" disabled={ai.assistantLoading || !query.trim()} onClick={() => void ai.runSearch()}>Find blocks</button>
          <button type="button" className="btn slim" disabled={ai.assistantLoading || !query.trim()} onClick={() => void ai.suggestAnimations()}>Suggest animations</button>
        </span>
      </form>
    </div>
  );
}
