import { AlertCircle, Check, CircleDashed, LoaderCircle, X } from 'lucide-react';
import type { PipelineRun, PipelineStage, TwinFinding } from '../../types';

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
      {run.status === 'budget_exhausted' ? 'The run used its model budget.' : run.status === 'cancelled' ? 'The run was cancelled.' : 'The run stopped.'}
      {pipeline?.error ? ` ${pipeline.error}` : ''}
    </p>}
    {storyboard && <div className="pipeline-section">
      <div className="pipeline-section-title">STORYBOARD · {storyboard.learningGoal}</div>
      <ol className="pipeline-beats">{storyboard.beats.map((beat) => {
        const status = beatStatus.get(beat.id);
        return <li key={beat.id} className={`pipeline-beat beat-${status?.status ?? 'pending'}`}>
          <strong>{beat.title}</strong> <small>{beat.durationSeconds}s{status?.verifies ? ' · verified claim' : ''}{status?.status === 'failed' ? ' · not built' : ''}</small>
          <p>{beat.narration}</p>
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
    {pipeline?.preview && <div className="pipeline-section">
      <div className="pipeline-section-title">PREVIEW · {pipeline.preview.status}{pipeline.preview.attempts.length > 1 ? ` · ${pipeline.preview.attempts.length} renders` : ''}</div>
    </div>}
    {pipeline?.vision && <div className="pipeline-section">
      <div className="pipeline-section-title">VISION · {pipeline.vision.status}{pipeline.vision.model ? ` · ${pipeline.vision.model}` : ''}</div>
      {pipeline.vision.detail && <small>{pipeline.vision.detail}</small>}
      {(pipeline.vision.issues?.length ?? 0) > 0 && <ul className="pipeline-findings">{pipeline.vision.issues!.map((issue, index) => <li key={index}>
        {issue.nodeId
          ? <button type="button" className="text-button" onClick={() => onFocusNode(issue.nodeId!, issue.description)}>{issue.severity} · {issue.description}</button>
          : <span>{issue.severity} · {issue.description}</span>}
      </li>)}</ul>}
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
