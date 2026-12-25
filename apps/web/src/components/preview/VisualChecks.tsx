import { useEffect, useId, useRef, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { api } from '../../api';
import { timesText } from '../../checkCoverage';
import type { RenderJob, VisionReview, VisionReviewState, VisualFinding, VisualReport } from '../../types';
import { queryKeys } from '../../workspace/queries';

const evidenceLabels: Record<VisualFinding['evidence'], string> = {
  pixels: 'Decoded pixels',
  estimated_geometry: 'Geometry estimate',
  pixels_and_estimate: 'Decoded pixels and geometry estimate',
  native_bounds: 'Manim label bounds',
  pixels_and_native_label: 'Manim label color and decoded backdrop',
  native_layout: 'Manim bounds across sampled frames',
  native_layout_and_estimate: 'Manim bounds and expected geometry',
};

const checkLabels: Record<VisualReport['checks'][number]['status'], string> = {
  checked: 'Checked', findings: 'Findings', incomplete: 'Incomplete', not_run: 'Not run',
};

const visionOutcomes: Record<VisionReview['status'], string> = {
  clear: 'No issues reported in the reviewed frames.',
  needs_revision: 'The model flagged issues for review.',
  inconclusive: 'The sampled frames gave an inconclusive result.',
};

type FindingTarget = Pick<VisualFinding, 'time' | 'nodeId' | 'message'> & { code: string };

export default function VisualChecks({ job, onJump, canRepair, onRepair, repairing }: {
  job: RenderJob;
  onJump: (finding: FindingTarget) => void;
  canRepair: (finding: VisualFinding) => boolean;
  onRepair: (index: number) => void;
  repairing: boolean;
}) {
  const [open, setOpen] = useState(false);
  const [objective, setObjective] = useState('');
  const dialog = useRef<HTMLDialogElement>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  const titleId = useId();
  const dialogId = useId();
  const queryClient = useQueryClient();
  const manifest = useQuery({ queryKey: queryKeys.renderManifest(job.id), queryFn: () => api.renderManifest(job.id),
    enabled: open, staleTime: Infinity });
  const report = manifest.data?.visualReport;
  const visionKey = queryKeys.visionReview(job.id);
  const vision = useQuery({ queryKey: visionKey, queryFn: () => api.visionReview(job.id),
    enabled: open && Boolean(report?.samples.length), refetchInterval: (query) => query.state.data?.running ? 1500 : false });
  const review = vision.data?.review;
  const submitReview = useMutation({ mutationFn: () => api.runVisionReview(job.id, objective),
    onSuccess: (result) => queryClient.setQueryData<VisionReviewState>(visionKey, (previous) =>
      previous ? { ...previous, running: false, review: result } : previous),
    onSettled: () => void queryClient.invalidateQueries({ queryKey: visionKey }),
  });
  const reviewing = submitReview.isPending || vision.data?.running;

  // The report is not modal, so the header and editor stay usable while it is open. It sits below the header,
  // and a press anywhere outside it, or Escape, closes it; that press still reaches what it was aimed at.
  useEffect(() => {
    const element = dialog.current;
    if (!open || !element) return;
    if (!element.open) element.show();
    const dismissOutside = (event: PointerEvent) => {
      const target = event.target as Node | null;
      if (target && (element.contains(target) || trigger.current?.contains(target))) return;
      element.close();
    };
    const dismissOnEscape = (event: KeyboardEvent) => {
      if (event.key === 'Escape') element.close();
    };
    // Capture: the canvas stops pointer events from bubbling, and a press there must still close the report.
    document.addEventListener('pointerdown', dismissOutside, true);
    document.addEventListener('keydown', dismissOnEscape);
    return () => {
      document.removeEventListener('pointerdown', dismissOutside, true);
      document.removeEventListener('keydown', dismissOnEscape);
    };
  }, [open]);

  return <>
    <button ref={trigger} type="button" className="text-button" aria-expanded={open} aria-controls={dialogId}
      onClick={() => open ? dialog.current?.close() : setOpen(true)}>
      Visual checks{job.visualFindingCount ? ` (${job.visualFindingCount})` : ''}
    </button>
    <dialog ref={dialog} id={dialogId} className="visual-checks-dialog" aria-labelledby={titleId} onClose={() => setOpen(false)}>
      <div className="visual-checks-heading">
        <h2 id={titleId}>Visual checks</h2>
        <button type="button" className="button button-outline compact" onClick={() => dialog.current?.close()}>Close</button>
      </div>
      {manifest.isPending && <p role="status">Loading the visual report…</p>}
      {manifest.isError && <p role="alert">Could not load the visual report.</p>}
      {report && <>
        <p>{report.samples.length ? `Sampled ${report.samples.length} frames from this export, at ${timesText(report.samples.map((sample) => sample.time))}.` : 'Frame assessment did not run for this export.'}</p>
        {report.findings.length > 0 && <ul className="visual-findings" aria-label="Visual findings">
          {report.findings.map((finding, index) => <li key={`${finding.code}-${finding.nodeId ?? ''}-${finding.relatedNodeId ?? ''}`}>
            <button type="button" className="button button-outline compact" onClick={() => {
              dialog.current?.close();
              onJump(finding);
            }}>View {finding.time.toFixed(2)}s</button>
            <div><strong>{finding.message}</strong><p>{finding.resolution}</p><small>{evidenceLabels[finding.evidence]}</small>
              {finding.referenceTime != null && <button className="text-button visual-finding-action" type="button" onClick={() => {
                dialog.current?.close();
                onJump({ ...finding, time: finding.referenceTime! });
              }}>View earlier frame {finding.referenceTime.toFixed(2)}s</button>}
              {canRepair(finding) && <button className="text-button visual-finding-action" type="button" disabled={repairing} onClick={() => {
                dialog.current?.close();
                onRepair(index);
              }}>Propose repair</button>}
            </div>
          </li>)}
        </ul>}
        {report.omittedFindings > 0 && <p>{report.omittedFindings} additional findings omitted.</p>}
        {!report.findings.length && report.samples.length > 0 && <p>No deterministic findings in the sampled frames.</p>}
        {(vision.data?.provider || review) && <section className="vision-review" aria-label="Vision review">
          <h3>Vision review</h3>
          {review && <>
            <p role="status">{visionOutcomes[review.status]} {review.model} reviewed {review.frames.length} frames, at {timesText(review.frames.map((frame) => frame.time))}.</p>
            {review.objective && <p>Objective reviewed · {review.objective}</p>}
            {review.issues.length > 0 && <ul className="visual-findings" aria-label="Vision findings">
              {review.issues.map((finding, index) => <li key={index}>
                <button className="button button-outline compact" type="button" onClick={() => {
                  dialog.current?.close();
                  onJump({ code: `vision.${finding.type}`, nodeId: finding.nodeId, time: finding.time, message: finding.description });
                }}>View {finding.time.toFixed(2)}s</button>
                <div><strong>{finding.description}</strong><p>{finding.severity} severity · {finding.type.replaceAll('_', ' ')}</p></div>
              </li>)}
            </ul>}
          </>}
          {vision.data?.available ? <form onSubmit={(event) => { event.preventDefault(); if (!reviewing) submitReview.mutate(); }}>
            <label><span>Visual objective (optional)</span>
              <textarea maxLength={600} rows={2} value={objective} onChange={(event) => setObjective(event.target.value)} />
            </label>
            <p>Send up to four sampled frames, block IDs, and your objective to {vision.data.provider === 'openai' ? 'OpenAI' : 'the configured Ollama server'} for advisory review.</p>
            <button className="button button-outline compact" disabled={reviewing} type="submit">{reviewing ? 'Reviewing frames…' : 'Send frames for review'}</button>
          </form> : vision.data?.provider && <p>Vision review requires a verified MP4 with sampled frames and a file size of at most 256 MiB.</p>}
          {submitReview.isError && <p role="alert">{submitReview.error.message}</p>}
        </section>}
        <ul className="visual-check-list" aria-label="Assessment coverage">
          {report.checks.map((check) => check.name === 'vision' && review
            ? <li key={check.name}><strong>{review.status === 'needs_revision' ? 'Findings' : review.status === 'inconclusive' ? 'Inconclusive' : 'Checked'}</strong> Vision model reviewed {review.frames.length} sampled frames.</li>
            : <li key={check.name}><strong>{checkLabels[check.status]}</strong> {check.detail}</li>)}
        </ul>
      </>}
    </dialog>
  </>;
}
