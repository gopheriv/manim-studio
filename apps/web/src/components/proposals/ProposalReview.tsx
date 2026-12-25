import { Suspense, useEffect, useMemo, useRef, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { checkCoverage, checkSummary } from '../../checkCoverage';
import { lazyPanel } from '../../lazyPanel';
import { api } from '../../api';
import { renderStageLabel } from '../../sceneOutputs';
import type {
  ComponentDefinition,
  GraphPatchOperation,
  GraphProposalReview,
  ProjectGraph,
  RenderJob,
  TimelineEvent,
} from '../../types';
import { visualRepairResult } from '../../visualRepair';
import { queryKeys } from '../../workspace/queries';
import MathReport from '../code/MathReport';
import { CheckCoverage } from './CheckCoverage';

const ProposalGraph = lazyPanel(() => import('./ProposalGraph'));

function describe(change: GraphPatchOperation): string {
  switch (change.op) {
    case 'add_node': return `Add ${change.node.componentId} (${change.node.id})`;
    case 'remove_node': return `Remove ${change.node_id}`;
    case 'replace_node': return `Replace ${change.node.id} with ${change.node.componentId}`;
    case 'update_parameters': return `Set parameters on ${change.node_id} to ${JSON.stringify(change.parameters)}`;
    case 'connect': return `Connect ${change.edge.source}.${change.edge.sourceHandle} to ${change.edge.target}.${change.edge.targetHandle}`;
    case 'disconnect': return `Disconnect ${change.edge_id}`;
    case 'add_event': return `Schedule ${change.event.nodeId} at ${change.event.start}s for ${change.event.duration}s`;
    case 'update_timing': return `Change ${change.event.nodeId} to start at ${change.event.start}s and play for ${change.event.duration}s`;
    case 'remove_event': return `Remove timeline event ${change.event_id}`;
    case 'update_scene_settings': return `Update scene settings to ${JSON.stringify(change.scene)}`;
  }
}

type CandidateRequest = { jobId?: string; abandoned: boolean };

function abandonCandidate(request: CandidateRequest | null) {
  if (!request || request.abandoned) return;
  request.abandoned = true;
  if (request.jobId) void api.cancelRender(request.jobId).catch(() => undefined);
}

export default function ProposalReview({
  proposal,
  baseGraph,
  baseTimeline,
  components,
  stale,
  applying,
  rejecting,
  repairing,
  onApply,
  onCommit,
  onReject,
  onRepair,
}: {
  proposal: GraphProposalReview;
  baseGraph: ProjectGraph;
  baseTimeline: TimelineEvent[];
  components: ComponentDefinition[];
  stale: boolean;
  applying: boolean;
  rejecting: boolean;
  repairing: boolean;
  onApply: (candidateJobId?: string) => void;
  onCommit?: (candidateJobId?: string) => void;
  onReject: () => void;
  onRepair: (index: number) => void;
}) {
  const [previewUrl, setPreviewUrl] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [candidate, setCandidate] = useState<RenderJob | null>(null);
  const candidateRequest = useRef<CandidateRequest | null>(null);
  const mountedRef = useRef(true);
  const previewRequestRef = useRef(0);
  const queryClient = useQueryClient();
  const source = proposal.visualRepair;
  const runId = proposal.runId;
  const runQuery = useQuery({
    queryKey: queryKeys.proposalRun(runId),
    queryFn: () => api.proposalRun(runId!),
    enabled: Boolean(runId),
  });
  const linkedJob = candidate ?? runQuery.data?.candidateRender;
  const jobKey = queryKeys.proposalCandidate(linkedJob?.id);
  const jobQuery = useQuery({
    queryKey: jobKey,
    queryFn: () => api.renderJob(linkedJob!.id),
    enabled: Boolean(linkedJob),
    refetchInterval: (query) => (!query.state.data || ['queued', 'running'].includes(query.state.data.status) ? 900 : false),
  });
  const job = jobQuery.data ?? linkedJob;
  const running = job?.status === 'queued' || job?.status === 'running';
  const reportQuery = useQuery({
    queryKey: queryKeys.renderManifest(job?.id),
    queryFn: () => api.renderManifest(job!.id),
    enabled: job?.status === 'succeeded',
    staleTime: Infinity,
  });
  const report = reportQuery.data?.visualReport;
  // The layout check knows which objects it cannot size. The sampled frames may have measured some of them.
  const twinQuery = useQuery({
    queryKey: queryKeys.proposalLayout(proposal.ir_digest),
    queryFn: () => api.checkTwin(proposal.graph, proposal.timeline, proposal.scene),
    enabled: Boolean(report),
    staleTime: Infinity,
    retry: false,
  });
  const blocks = useMemo(() => new Map(proposal.graph.nodes.map((node) => [node.id, components.find((component) => component.id === node.componentId)])), [components, proposal.graph]);
  const coverage = useMemo(() => checkCoverage(twinQuery.data, report,
    new Set([...blocks].flatMap(([id, block]) => (block?.executionBehavior === 'object' ? [id] : [])))), [blocks, report, twinQuery.data]);
  const coverageLines = <CheckCoverage coverage={coverage} nameOf={(id) => blocks.get(id)?.name ?? id} />;
  const visual = source && (reportQuery.isSuccess || reportQuery.isError) ? visualRepairResult(source, report) : null;
  const canApply = !stale && !applying && !rejecting && !repairing && proposal.patch.operations.length > 0 && (!source || (!busy && !running && visual?.verified));

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      previewRequestRef.current += 1;
      abandonCandidate(candidateRequest.current);
    };
  }, []);
  useEffect(() => {
    if (stale) abandonCandidate(candidateRequest.current);
  }, [stale]);
  useEffect(() => {
    if (job && !running && candidateRequest.current?.jobId === job.id) candidateRequest.current = null;
  }, [job, running]);

  useEffect(() => () => {
    if (previewUrl) URL.revokeObjectURL(previewUrl);
  }, [previewUrl]);

  async function preview() {
    const time = Math.max(0, ...proposal.timeline.map((event) => event.start + event.duration));
    const requestId = ++previewRequestRef.current;
    setBusy(true);
    setError('');
    try {
      const result = await api.previewFrame(proposal.graph, proposal.timeline, proposal.scene, time);
      if (!mountedRef.current || requestId !== previewRequestRef.current) return;
      setPreviewUrl(URL.createObjectURL(result.blob));
    } catch (cause) {
      if (mountedRef.current && requestId === previewRequestRef.current) {
        setError(cause instanceof Error ? cause.message : 'Could not preview this proposal.');
      }
    } finally {
      if (mountedRef.current && requestId === previewRequestRef.current) setBusy(false);
    }
  }

  async function renderCandidate() {
    setBusy(true);
    setError('');
    try {
      if (runId) {
        setCandidate(await api.renderProposal(runId));
        return;
      }
      if (source && proposal.patch.scene_id) {
        const request: CandidateRequest = { abandoned: false };
        candidateRequest.current = request;
        const queued = await api.render(
          null,
          proposal.graph,
          proposal.timeline,
          proposal.scene,
          proposal.patch.scene_id,
          source.candidateIrDigest,
          'Visual repair candidate',
        );
        if (request.abandoned) {
          await api.cancelRender(queued.id);
          return;
        }
        request.jobId = queued.id;
        setCandidate(queued);
      }
    } catch (cause) {
      if (!candidateRequest.current?.abandoned) setError(cause instanceof Error ? cause.message : 'Could not render the candidate.');
    } finally {
      setBusy(false);
    }
  }

  async function cancelCandidate() {
    if (!job || !running) return;
    try {
      queryClient.setQueryData(jobKey, await api.cancelRender(job.id));
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : 'Could not cancel the candidate render.');
    }
  }

  return (
    <section className="proposal-review" aria-label={source ? 'Visual repair review' : 'AI proposal review'}>
      <div>
        <h3>{source ? 'Review visual repair' : 'Review AI proposal'}</h3>
        <p>{proposal.patch.reason}</p>
        {source && (
          <p>
            {source.finding.message}{' '}
            <a href={`/api/renders/${source.jobId}/manifest`} target="_blank" rel="noreferrer">Original report</a>
          </p>
        )}
        {proposal.patch.operations.length ? (
          <ul aria-label="Proposed edits">
            {proposal.patch.operations.map((operation, index) => <li key={index}>{describe(operation)}</li>)}
          </ul>
        ) : (
          <p>The proposal contains no changes.</p>
        )}
        {stale && <p role="status">The scene changed. Request a new proposal to apply edits.</p>}
        {visual && (
          <p role="status">
            {visual.message}{' '}
            {job?.manifestUrl && <a href={job.manifestUrl} target="_blank" rel="noreferrer">Candidate report</a>}
          </p>
        )}
        {visual && report && !runId && coverageLines}
        {!!proposal.repairEvidence?.length && (
          <details>
            <summary>Repair sources</summary>
            <ul>
              {proposal.repairEvidence.map((item) => (
                <li key={item.recordId} title={item.sourceUrl}>{item.title} · {item.sourceTitle}</li>
              ))}
            </ul>
          </details>
        )}
        <MathReport findings={proposal.mathFindings} />
        <div className="proposal-actions">
          <Suspense fallback={<button type="button" className="button button-outline" disabled>View proposed graph</button>}>
            <ProposalGraph
              proposal={proposal}
              baseGraph={baseGraph}
              baseTimeline={baseTimeline}
              components={components}
              stale={stale}
            />
          </Suspense>
          <button className="button button-primary" disabled={!canApply} onClick={() => onApply(source ? job?.id : undefined)}>
            {applying ? 'Applying…' : 'Apply proposal'}
          </button>
          {onCommit && (
            <button className="button button-outline" disabled={!canApply} onClick={() => onCommit(source ? job?.id : undefined)}>
              Apply and save revision
            </button>
          )}
          {(source || runId) && (
            <>
              <button
                className="button button-outline"
                disabled={busy || running || stale || applying || rejecting || Boolean(runId && job)}
                onClick={() => void renderCandidate()}
              >
                {busy || running ? 'Rendering candidate…' : 'Render and check candidate'}
              </button>
              {running && (
                <button className="button button-quiet" onClick={() => void cancelCandidate()}>Cancel candidate render</button>
              )}
            </>
          )}
          {!source && (
            <button className="button button-outline" disabled={busy || running || stale} onClick={() => void preview()}>
              {busy && !runId ? 'Rendering candidate…' : 'Preview candidate'}
            </button>
          )}
          <button className="button button-quiet" disabled={applying || rejecting || repairing} onClick={onReject}>
            {rejecting ? 'Rejecting…' : 'Reject proposal'}
          </button>
        </div>
        {source && !job && !busy && !error && <p>Render the candidate to check the finding before applying.</p>}
        {job && running && (
          <p role="status" aria-label="Candidate render progress">
            {renderStageLabel(job)}{(job.attempt ?? 0) > 1 && ` · Attempt ${job.attempt}`}
          </p>
        )}
        {job?.status === 'succeeded' && reportQuery.isPending && <p role="status">Checking the candidate export…</p>}
        {runId && report && (
          <div>
            <p role="status">
              {checkSummary(report.status, coverage)}
              {job?.manifestUrl && <> <a href={job.manifestUrl} target="_blank" rel="noreferrer">Candidate report</a></>}
            </p>
            {coverageLines}
            {!!report.findings.length && (
              <ul aria-label="Candidate visual findings">
                {report.findings.map((finding, index) => (
                  <li key={index}>
                    {finding.message}
                    {!source && finding.boundsPx && (
                      (finding.code === 'visual.object_framing' && finding.evidence === 'native_layout')
                      || (['native_bounds', 'pixels_and_native_label'].includes(finding.evidence)
                        && ['visual.label_clipping', 'visual.offscreen', 'visual.label_overlap', 'visual.label_small', 'visual.label_low_contrast'].includes(finding.code))
                    ) && (
                      <button
                        className="text-button"
                        disabled={stale || applying || rejecting || repairing}
                        onClick={() => onRepair(index)}
                      >
                        {repairing ? 'Preparing repair…' : 'Propose repair'}
                      </button>
                    )}
                  </li>
                ))}
              </ul>
            )}
          </div>
        )}
        {runId && reportQuery.isError && <p role="alert">Could not read the candidate report.</p>}
        {job?.status === 'failed' && <p role="alert">{job.message ?? 'The candidate render failed.'}</p>}
        {job?.status === 'cancelled' && <p role="status">Candidate render cancelled.</p>}
        {jobQuery.isError && <p role="alert">Could not read candidate render status.</p>}
        {error && <p role="alert">{error}</p>}
      </div>
      {previewUrl && <img src={previewUrl} alt="Manim preview of the proposed scene" />}
      {job?.status === 'succeeded' && job.artifactUrl && (
        <video
          src={job.artifactUrl}
          aria-label="Candidate render"
          controls
          preload="metadata"
          onLoadedMetadata={source ? ({ currentTarget }) => { currentTarget.currentTime = Math.min(source.finding.time, currentTarget.duration); } : undefined}
        />
      )}
    </section>
  );
}
