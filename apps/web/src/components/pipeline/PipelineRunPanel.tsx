import { AlertCircle, Check, CircleDashed, LoaderCircle, X } from 'lucide-react';
import type { ClaimOutcome, LessonProblem, LessonStatus, PipelineClaim, PipelineRun, PipelineStage, TwinFinding } from '../../types';

const STAGES: { id: PipelineStage; label: string }[] = [
  { id: 'storyboarding', label: 'Storyboard' },
  { id: 'lowering', label: 'Build blocks' },
  { id: 'validating', label: 'Compile & verify' },
  { id: 'simulating', label: 'Visual twin' },
  { id: 'rendering_preview', label: 'Preview render' },
  { id: 'inspecting', label: 'Vision check' },
];
const ACTIVE = new Set(['created', 'retrieving', 'proposing', 'validating', 'repairing', ...STAGES.map((stage) => stage.id)]);

export function isPipelineActive(status: string): boolean {
  return ACTIVE.has(status);
}

function stageState(run: PipelineRun, index: number): 'done' | 'active' | 'pending' | 'failed' {
  const current = STAGES.findIndex((stage) => stage.id === run.pipeline?.stage);
  if (run.status === 'ready_for_review' || run.status === 'applied' || run.status === 'committed') return 'done';
  if (index < current) return 'done';
  if (index > current) return 'pending';
  return isPipelineActive(run.status) ? 'active' : 'failed';
}

const CLAIM_LABEL: Record<ClaimOutcome, string> = {
  verified: 'verified', disproved: 'disproved', unsupported: 'not checked', skipped: 'skipped', pending: 'pending',
};
const CLAIM_MARK: Record<ClaimOutcome, string> = { verified: '✓', disproved: '✕', unsupported: '?', skipped: '–', pending: '…' };

function problemText(problem: LessonProblem): string {
  if (problem.kind === 'beat_dropped') return `Beat “${problem.title}” was not built: ${problem.detail}`;
  if (problem.kind === 'check_failed') return `Check failed${problem.statement ? ` for “${problem.statement}”` : ''}: ${problem.detail}`;
  if (problem.kind === 'claim_unverified' || problem.kind === 'claim_unseen') return `“${problem.statement}” · ${problem.detail}`;
  if (problem.kind === 'review_flagged') return `Final review${problem.nodeId ? ` (${problem.nodeId})` : ''}: ${problem.detail}`;
  return problem.detail;
}

const LESSON_LABEL: Record<LessonStatus['status'], string> = {
  complete: 'Complete lesson', partial: 'Partial lesson', flagged: 'Lesson needs review',
};

function stopMessage(run: PipelineRun): string {
  if (run.status === 'budget_exhausted') return run.failureStatus === 408 ? 'The run timed out.' : 'The run used its model budget.';
  return run.status === 'cancelled' ? 'The run was cancelled.' : 'The run stopped.';
}

function formatSeconds(milliseconds: number): string {
  return milliseconds < 1000 ? `${milliseconds} ms` : `${(milliseconds / 1000).toFixed(1)} s`;
}

export default function PipelineRunPanel({ run, onCancel, onFocusNode, onRenderFinal, canRenderFinal }: {
  run: PipelineRun;
  onCancel: () => void;
  onFocusNode: (nodeId: string, message: string) => void;
  onRenderFinal?: () => void;
  canRenderFinal: boolean;
}) {
  const pipeline = run.pipeline;
  const active = isPipelineActive(run.status);
  const failed = ['failed', 'budget_exhausted', 'cancelled', 'superseded'].includes(run.status);
  const storyboard = pipeline?.storyboard;
  const beatStatus = new Map((pipeline?.beats ?? []).map((beat) => [beat.id, beat]));
  const twin = pipeline?.twin;
  const twinFindings: TwinFinding[] = twin?.findings ?? [];
  const recheck = pipeline?.visionAfterRepair;
  const hasFinalVision = recheck?.status === 'clear' || recheck?.status === 'needs_revision';
  const vision = hasFinalVision ? recheck : pipeline?.vision;
  return <section className="pipeline-run" aria-label="AI animation pipeline">
    <header className="pipeline-run-heading">
      <div>
        <strong>{storyboard?.title ?? 'Creating animation'}</strong>
        <small>{run.model ? `${run.model}` : 'Model'}{run.modelUsage ? ` · ${run.modelUsage.calls} model calls · ${run.modelUsage.reportedOutputTokens.toLocaleString()} output tokens` : ''}</small>
      </div>
      {active && <button type="button" className="button button-quiet compact" onClick={onCancel}><X size={13} /> Cancel</button>}
    </header>
    <ol className="pipeline-stages" aria-label="Pipeline stages">
      {STAGES.map((stage, index) => {
        const state = stageState(run, index);
        return <li key={stage.id} className={`pipeline-stage stage-${state}`} aria-current={state === 'active' ? 'step' : undefined}>
          {state === 'done' ? <Check size={12} /> : state === 'active' ? <LoaderCircle size={12} className="spin" /> : state === 'failed' ? <AlertCircle size={12} /> : <CircleDashed size={12} />}
          <span>{stage.label}</span>
        </li>;
      })}
    </ol>
    {failed && <p className="pipeline-error" role="alert">
      {stopMessage(run)}
      {pipeline?.error ? ` ${pipeline.error}` : ''}
    </p>}
    {pipeline?.lesson && <div className={`pipeline-lesson lesson-${pipeline.lesson.status}`} role="status" aria-label="Lesson status">
      <strong>{LESSON_LABEL[pipeline.lesson.status]}</strong>
      {pipeline.lesson.beats && <small>Beats · {pipeline.lesson.beats.built} of {pipeline.lesson.beats.planned} built</small>}
      <small>Math · {pipeline.lesson.claims.verified} verified · {pipeline.lesson.claims.disproved} disproved · {pipeline.lesson.claims.unsupported} not checked{pipeline.lesson.claims.skipped ? ` · ${pipeline.lesson.claims.skipped} skipped` : ''}</small>
      {pipeline.lesson.visualReview && <small>Visual review · {pipeline.lesson.visualReview.replaceAll('_', ' ')}</small>}
      {pipeline.lesson.problems.length > 0 && <ul>{pipeline.lesson.problems.map((problem, index) => <li key={index} data-problem={problem.kind}>{problemText(problem)}</li>)}</ul>}
    </div>}
    {storyboard && <div className="pipeline-section">
      <div className="pipeline-section-title">STORYBOARD · {storyboard.learningGoal}</div>
      <ol className="pipeline-beats">{storyboard.beats.map((beat) => {
        const status = beatStatus.get(beat.id);
        const claims: PipelineClaim[] = status?.claims ?? beat.claims.map((claim) => ({
          id: claim.id ?? claim.statement, kind: claim.kind, statement: claim.statement, checkNodeId: null, outcome: 'pending', detail: null,
        }));
        return <li key={beat.id} className={`pipeline-beat beat-${status?.status ?? 'pending'}`}>
          <strong>{beat.title}</strong> <small>{beat.durationSeconds}s{status?.status === 'failed' ? ' · not built' : ''}
            {status?.durationMs !== undefined ? ` · ${formatSeconds(status.durationMs)} processing` : ''}</small>
          <p>{beat.narration}</p>
          {claims.length > 0 && <ul className="pipeline-claims" aria-label={`Claims in ${beat.title}`}>{claims.map((claim) => <li key={claim.id} className={`pipeline-claim claim-${claim.outcome}`} title={claim.detail ?? undefined}>
            <span className="claim-mark" aria-hidden="true">{CLAIM_MARK[claim.outcome]}</span>
            <span className="claim-statement">{claim.statement}{claim.checkSummary && claim.checkSummary !== claim.statement && <small className="claim-check">checks {claim.checkSummary}</small>}
              {claim.required && <small>Required</small>}
              {claim.presentation?.status === 'observed' && <small>Objects visible at {claim.presentation.time!.toFixed(2)}s</small>}
              {claim.presentation?.missingObjectIds?.length ? <small>Missing from preview: {claim.presentation.missingObjectIds.join(', ')}</small> : null}
            </span>
            {claim.checkNodeId
              ? <button type="button" className="text-button claim-outcome" onClick={() => onFocusNode(claim.checkNodeId!, claim.detail ?? claim.statement)}>{CLAIM_LABEL[claim.outcome]}</button>
              : <small className="claim-outcome">{CLAIM_LABEL[claim.outcome]}</small>}
          </li>)}</ul>}
        </li>;
      })}</ol>
    </div>}
    {twin && <div className="pipeline-section">
      <div className="pipeline-section-title">VISUAL TWIN · {twin.passed ? 'passed' : 'issues remain'} · {twin.samples} samples{twin.gaps.length ? ` · ${twin.gaps.length} block${twin.gaps.length === 1 ? '' : 's'} need a rendered frame` : ''}</div>
      {twinFindings.length > 0 && <ul className="pipeline-findings">{twinFindings.slice(0, 8).map((finding, index) => <li key={`${finding.code}-${index}`}>
        {finding.nodeId
          ? <button type="button" className="text-button" onClick={() => onFocusNode(finding.nodeId!, finding.message)}>{finding.severity === 'error' ? '●' : '○'} {finding.message}</button>
          : <span>○ {finding.message}</span>}
      </li>)}</ul>}
      {(pipeline?.autoFixes.length ?? 0) > 0 && <small>{pipeline!.autoFixes.length} automatic layout fix{pipeline!.autoFixes.length === 1 ? '' : 'es'} applied.</small>}
    </div>}
    {(pipeline?.repairs.length ?? 0) > 0 && <div className="pipeline-section">
      <div className="pipeline-section-title">TARGETED REPAIRS</div>
      <ul className="pipeline-findings">{pipeline!.repairs.map((repair, index) => <li key={index}>
        <span>{repair.outcome === 'applied' ? '✓' : '✕'} {repair.stage}: {repair.summary ?? repair.detail ?? repair.issues[0]}</span>
      </li>)}</ul>
    </div>}
    {(pipeline?.repairChecks?.length ?? 0) > 0 && <div className="pipeline-section">
      <div className="pipeline-section-title">REPAIR RE-CHECK · on the confirming render</div>
      <ul className="pipeline-findings">{pipeline!.repairChecks!.map((check, index) => <li key={index} className={`repair-check check-${check.outcome}`}>
        <span>{check.outcome === 'fixed' ? '✓ fixed' : check.outcome === 'remains' ? '✕ still there' : '? not checked'} · {check.message}{check.detail ? ` — ${check.detail}` : ''}</span>
      </li>)}</ul>
    </div>}
    {pipeline?.preview && <div className="pipeline-section">
      <div className="pipeline-section-title">PREVIEW · {pipeline.preview.status}{pipeline.preview.attempts.length > 1 ? ` · ${pipeline.preview.attempts.length} renders` : ''}</div>
    </div>}
    {vision && <div className="pipeline-section">
      <div className="pipeline-section-title">{hasFinalVision ? 'FINAL VISION' : 'VISION'} · {vision.status}{vision.model ? ` · ${vision.model}` : ''}</div>
      {vision.detail && <small>{vision.detail}</small>}
      {recheck && !hasFinalVision && <p>Vision could not confirm the repaired preview. The earlier review is shown here.</p>}
      {(vision.issues?.length ?? 0) > 0 && <ul className="pipeline-findings">{vision.issues!.map((issue, index) => {
        const target = issue.nodeId ?? issue.attribution?.nodeIds[0];
        return <li key={index}>
        {target
          ? <button type="button" className="text-button" onClick={() => onFocusNode(target, issue.description)}>{issue.severity} · {issue.description}</button>
          : <span>{issue.severity} · {issue.description}</span>}
        {issue.unconfirmed && <small>The repaired preview was not reviewed at this moment.</small>}
        {issue.attribution && <small>{issue.attribution.detail}</small>}
      </li>; })}</ul>}
    </div>}
    {(pipeline?.log.length ?? 0) > 0 && <details className="pipeline-section">
      <summary>Stage timings</summary>
      <ul className="pipeline-findings">{pipeline!.log.map((entry, index) => <li key={index}><span>{entry.stage} · {entry.outcome} · {formatSeconds(entry.durationMs)}{entry.detail ? ` · ${entry.detail}` : ''}</span></li>)}</ul>
    </details>}
    {onRenderFinal && <div className="pipeline-final">
      <span>Applied to the scene. Render the full-quality MP4 when you are ready.</span>
      <button type="button" className="button button-render compact" disabled={!canRenderFinal} onClick={onRenderFinal}>Render final MP4 · 1080p</button>
    </div>}
  </section>;
}
