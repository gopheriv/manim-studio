import { X } from 'lucide-react';
import { browserWorkspace } from '../../api';
import { animationCount } from '../../renderRecovery';
import { formatElapsed } from '../../renderStatus';
import { renderStageLabel } from '../../sceneOutputs';
import { useStatusHint } from '../../statusHint';
import type { HealthStatus, RendererStatus, RenderJob } from '../../types';
import type { WorkspaceMessage } from '../../workspace/types';
import { workspaceLabel } from '../../workspaceLabels';

const ORDER = ['queued', 'preparing', 'running', 'encoding', 'verifying'];

function rendererText(remote: RendererStatus | null, health: HealthStatus | undefined): { text: string; title: string } {
  if (remote) {
    if (remote.available) return { text: 'Renderer online', title: `Rendering on ${remote.name} · ManimCE ${remote.manimCE}` };
    return remote.configured
      ? { text: 'Renderer offline', title: `${remote.name} is offline` }
      : { text: 'No renderer', title: 'No renderer connected' };
  }
  return {
    text: health?.manimCE ? 'ManimCE ready' : 'Manim unavailable',
    title: [health?.manimCE ? `ManimCE ${health.manimCE}` : 'ManimCE not found', health?.ffmpeg ? 'FFmpeg ready' : 'FFmpeg missing',
      health?.latex ? 'LaTeX ready' : 'LaTeX missing'].join(' · '),
  };
}

/** One line for what is happening now: a render, the last message with its undo, or the first problem. */
export function StatusBar({ message, job, renderActive, renderElapsed, problems, blockCount, size, remoteRenderer, health, onDismiss, onShowProblem }: {
  message: WorkspaceMessage | null;
  job: RenderJob | null;
  renderActive: boolean;
  renderElapsed: number | null;
  problems: number;
  blockCount: number;
  size: string;
  remoteRenderer: RendererStatus | null;
  health: HealthStatus | undefined;
  onDismiss: () => void;
  onShowProblem: () => void;
}) {
  const hint = useStatusHint((state) => state.hint);
  const renderer = rendererText(remoteRenderer, health);
  const count = job && animationCount(job);
  const step = job ? ORDER.indexOf(job.stage ?? job.status) : -1;
  const tone = message?.kind === 'error' ? ' bad' : !message && problems && !renderActive ? ' warn' : '';
  return (
    <footer className={`status${tone}`}>
      {message ? (
        <span className={`toast toast-${message.kind} job`} role={message.kind === 'error' ? 'alert' : 'status'}>
          <span className="cut" title={message.text}>{message.text}</span>
          {message.action && <button type="button" className="link" onClick={message.action.run}>{message.action.label}</button>}
          <button type="button" className="icon tiny" onClick={onDismiss} aria-label="Dismiss"><X size={12} /></button>
        </span>
      ) : renderActive && job ? (
        <span className="job" aria-hidden="true">
          {renderStageLabel(job)}
          {count && <span className="mono">{count}</span>}
          {step >= 0 && <span className="meter"><span className="fill" style={{ width: `${job.progress?.percent ?? ((step + 1) / ORDER.length) * 100}%` }} /></span>}
          {renderElapsed != null && <span className="mono">{formatElapsed(renderElapsed)}</span>}
        </span>
      ) : hint ? <span className="job"><span className="cut">{hint}</span></span> : problems > 0 ? (
        <span className="job">{problems} problem{problems === 1 ? '' : 's'} in the graph
          <button type="button" className="link" onClick={onShowProblem}>Next problem</button></span>
      ) : <span className="job">Ready</span>}
      <span className="grow" />
      <span role="status" aria-label="Renderer status" title={renderer.title}>{renderer.text}</span>
      <span className="status-workspace">{workspaceLabel(browserWorkspace())}</span>
      <span>{blockCount} block{blockCount === 1 ? '' : 's'}</span>
      <span className="mono">{size}</span>
    </footer>
  );
}
