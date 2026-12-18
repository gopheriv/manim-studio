import { Terminal } from 'lucide-react';
import { renderStageLabel } from '../../sceneOutputs';
import type { MathFinding, RenderJob, ValidationIssue } from '../../types';
import MathReport from '../code/MathReport';
import { EditorIssues } from './CodePanel';

export function LogsPanel({
  text,
  job,
  findings,
  onCancel,
  onIssue,
  onMathField,
}: {
  text: string;
  job: RenderJob | null;
  findings?: MathFinding[];
  onCancel: () => void;
  onIssue?: (issue: ValidationIssue) => void;
  onMathField: (nodeId: string, parameter: string) => void;
}) {
  return (
    <div className="logs-panel">
      <div className="logs-header">
        <span><Terminal size={14} /> RENDER CONSOLE</span>
        {job && (
          <span className={`job-chip job-${job.status}`}>
            {renderStageLabel(job)}{job.message ? ` · ${job.message}` : ''}
          </span>
        )}
        {(job?.status === 'queued' || job?.status === 'running') && (
          <button className="text-button danger-text" onClick={onCancel}>Cancel job</button>
        )}
      </div>
      <MathReport findings={findings} onSelect={onMathField} />
      <EditorIssues issues={job?.diagnostics ?? []} onIssue={onIssue} />
      <pre>{text}</pre>
    </div>
  );
}
