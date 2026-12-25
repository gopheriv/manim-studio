import { useState } from 'react';
import { LoaderCircle, X } from 'lucide-react';
import { animationCount, backendName, drawing, RECOVERY_LABELS, timeLeft, type Recovery } from '../../renderRecovery';
import { formatElapsed } from '../../renderStatus';
import { renderStageLabel } from '../../sceneOutputs';
import type { RenderBackend, RenderJob, ValidationIssue } from '../../types';

const SHOWN = 3;
/** From here on it is worth saying when a render will be stopped, or that nothing has moved. */
const LONG_SECONDS = 60;
const QUIET_SECONDS = 30;

function RenderMeter({ job }: { job: RenderJob }) {
  const percent = drawing(job) ? job.progress?.percent ?? null : job.stage === 'encoding' || job.stage === 'verifying' ? 99 : null;
  return (
    <span className="meter" role="progressbar" aria-label="Render progress" aria-valuemin={0} aria-valuemax={100}
      aria-valuenow={percent === null ? undefined : Math.floor(percent)}>
      <span className="fill" style={{ width: `${percent ?? 0}%` }} />
    </span>
  );
}

/** A running render: how far it is, what it draws, how long it still takes. */
export function RenderProgressRow({ job, label, backend, elapsed, note, onCancel, onUseGraphicsCard, onShowBlock }: {
  job: RenderJob;
  label: string | null;
  backend: RenderBackend;
  elapsed: number | null;
  note: string | null;
  onCancel: () => void;
  /** Set when the graphics card would be much faster than the renderer in use. */
  onUseGraphicsCard?: () => void;
  onShowBlock: (nodeId: string) => void;
}) {
  const progress = drawing(job) ? job.progress : null;
  const count = animationCount(job);
  const left = timeLeft(job);
  const nodeId = progress?.currentNodeId;
  // What has been drawn so far, and when that last changed.
  const drawn = `${job.id} ${job.stage} ${progress?.percent} ${progress?.completedAnimations}`;
  const [seen, setSeen] = useState({ drawn, at: elapsed ?? 0 });
  if (seen.drawn !== drawn) setSeen({ drawn, at: elapsed ?? 0 });
  const quiet = progress && elapsed != null ? elapsed - seen.at : 0;
  return (
    <div className="render-progress" aria-label="Render">
      <div>
        <LoaderCircle size={13} className="spin" aria-hidden="true" />
        {/* Only the stage is read out; the numbers change too often. */}
        <span role="status" aria-label="Render progress">{renderStageLabel(job)}{label ? ` · ${label}` : ''} · {backendName(job.rendererBackend ?? backend)}{job.rendererName ? ` on ${job.rendererName}` : ''}</span>
        <RenderMeter job={job} />
        <span className="mono render-percent">{progress?.percent != null ? `${Math.floor(progress.percent)}%` : ''}</span>
        <button type="button" className="btn slim" aria-label="Cancel render" onClick={onCancel}>Cancel</button>
      </div>
      <div className="dim">
        {count && <span className="mono">{count}</span>}
        {progress?.currentLabel && (nodeId
          ? <button type="button" className="link cut" title="Show this block" onClick={() => onShowBlock(nodeId)}>{progress.currentLabel}</button>
          : <span className="cut">{progress.currentLabel}</span>)}
        {(job.status === 'queued' || job.message?.startsWith('Reconnecting ')) && job.message && <span>{job.message}</span>}
        {(job.attempt ?? 0) > 1 && <span>Attempt {job.attempt}</span>}
        {note && !count && <span>{note}</span>}
        <span className="render-times mono">
          {quiet >= QUIET_SECONDS ? <span>nothing new for {formatElapsed(quiet)}</span> : left && <span>{left}</span>}
          {job.limitSeconds != null && elapsed != null && elapsed >= LONG_SECONDS && drawing(job)
            && <span title="A render that takes longer is stopped. Its log is kept.">stops at {formatElapsed(job.limitSeconds)}</span>}
          {elapsed != null && <span className="progress-elapsed" role="timer">{formatElapsed(elapsed)}</span>}
        </span>
      </div>
      {onUseGraphicsCard && <div className="dim render-advice">
        <span>3D at full size takes minutes without the graphics card.</span>
        <button type="button" className="link" title="Cancels this render and starts it again" onClick={onUseGraphicsCard}>Use the graphics card</button>
      </div>}
    </div>
  );
}

export function RenderReady({ stale, onShow, onDismiss }: { stale: boolean; onShow: () => void; onDismiss: () => void }) {
  return (
    <div className="preview-progress render-ready" role="status" aria-label="Render ready">
      <span>{stale ? 'The render is ready. It does not have your latest changes.' : 'The render is ready.'}</span>
      <button type="button" className="btn slim" onClick={onShow}>Show the MP4</button>
      <button type="button" className="icon tiny" aria-label="Dismiss" onClick={onDismiss}><X size={12} /></button>
    </div>
  );
}

/** Why a render or a still did not work, where in the scene, and what can be done about it. */
export function RenderFailure({ title, warning = false, issues, actions, nodeName, busy, onShowBlock, onRecover, onOpenLog, onDismiss }: {
  title: string;
  /** The render worked, with something to look at. */
  warning?: boolean;
  issues: readonly ValidationIssue[];
  actions: readonly Recovery[];
  nodeName: (nodeId: string) => string | undefined;
  busy: boolean;
  onShowBlock: (issue: ValidationIssue) => void;
  onRecover: (action: Recovery) => void;
  onOpenLog?: () => void;
  onDismiss: () => void;
}) {
  const [all, setAll] = useState(false);
  const shown = all ? issues : issues.slice(0, SHOWN);
  // Several blocks with the same problem share its advice.
  const advice = [...new Set(shown.map((issue) => issue.resolution).filter(Boolean))];
  return (
    <section className={`render-failure${warning ? ' is-warning' : ''}`} role={warning ? 'status' : 'alert'} aria-label={title}>
      <header>
        <strong>{title}</strong>
        <button type="button" className="icon tiny" aria-label="Dismiss" onClick={onDismiss}><X size={12} /></button>
      </header>
      <ul>
        {shown.map((issue, index) => {
          const name = issue.nodeId ? nodeName(issue.nodeId) : undefined;
          return (
            <li key={`${issue.code}-${issue.nodeId ?? ''}-${index}`}>
              <span>{issue.message}</span>
              {name && <button type="button" className="link" onClick={() => onShowBlock(issue)}>Show {name}</button>}
            </li>
          );
        })}
      </ul>
      {issues.length > SHOWN && !all && <button type="button" className="link" onClick={() => setAll(true)}>{issues.length - SHOWN} more</button>}
      {advice.map((text) => <p key={text}>{text}</p>)}
      {(actions.length > 0 || onOpenLog) && (
        <div className="render-failure-actions">
          {actions.map((action, index) => (
            <button key={action} type="button" className={`btn slim${index === 0 ? ' on' : ''}`} disabled={busy} onClick={() => onRecover(action)}>
              {RECOVERY_LABELS[action]}
            </button>
          ))}
          {onOpenLog && <button type="button" className="btn slim" onClick={onOpenLog}>Open the full log</button>}
        </div>
      )}
    </section>
  );
}
