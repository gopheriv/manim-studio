import { Suspense } from 'react';
import { AlertCircle, Code2, LoaderCircle, Sparkles } from 'lucide-react';
import { lazyPanel } from '../../lazyPanel';
import type { MathFinding, ValidationIssue } from '../../types';
import MathReport from '../code/MathReport';

const PythonSource = lazyPanel(() => import('../code/PythonSource'));

export function EditorIssues({
  issues,
  onIssue,
}: {
  issues: ValidationIssue[];
  onIssue?: (issue: ValidationIssue) => void;
}) {
  if (issues.length === 0) return null;
  return (
    <div className="code-issues">
      {issues.map((issue, index) => {
        const interval = issue.start != null && issue.end != null ? ` · ${issue.start}–${issue.end}s` : '';
        const parameters = issue.parameters?.length ? ` · Parameters: ${issue.parameters.join(', ')}.` : '';
        const detail = `${issue.message}${interval}${parameters}${issue.resolution ? ` ${issue.resolution}` : ''}`;
        const canFocus = onIssue && (issue.nodeId || issue.edgeId || issue.eventId);
        const title = issue.code.startsWith('timeline.')
          ? 'Show timeline issue'
          : issue.edgeId
            ? `Select connection ${issue.edgeId}`
            : `Select node ${issue.nodeId}`;
        return canFocus ? (
          <button key={`${issue.code}-${index}`} type="button" title={title} onClick={() => onIssue(issue)}>
            <AlertCircle size={12} />{detail}
          </button>
        ) : (
          <span key={`${issue.code}-${index}`}><AlertCircle size={12} />{detail}</span>
        );
      })}
    </div>
  );
}

export function CodePanel({
  code,
  sourceLine,
  issues,
  findings,
  repairEnabled,
  repairing,
  onCompile,
  onRepair,
  onIssue,
  onMathField,
}: {
  code: string;
  sourceLine?: number;
  issues: ValidationIssue[];
  findings?: MathFinding[];
  repairEnabled: boolean;
  repairing: boolean;
  onCompile: () => void;
  onRepair: () => void;
  onIssue?: (issue: ValidationIssue) => void;
  onMathField: (nodeId: string, parameter: string) => void;
}) {
  const issueList = <EditorIssues issues={issues} onIssue={onIssue} />;
  const report = <MathReport findings={findings} onSelect={onMathField} />;
  const repairButton = issues.length > 0 && repairEnabled && (
    <button className="button button-compile compact" onClick={onRepair} disabled={repairing}>
      {repairing ? <LoaderCircle className="spin" size={14} /> : <Sparkles size={14} />}
      {repairing ? 'Repairing graph' : 'Repair with AI'}
    </button>
  );

  if (!code) {
    return (
      <div className="dock-empty">
        <Code2 size={20} />
        <strong>No compiled scene yet</strong>
        <span>Compile the current graph to inspect its deterministic ManimCE source.</span>
        {issueList}
        {report}
        {repairButton}
        <button className="button button-outline compact" onClick={onCompile}>
          <Code2 size={14} /> Compile scene
        </button>
      </div>
    );
  }

  return (
    <div className="code-panel">
      <div className="code-gutter">
        <span>GENERATED PYTHON · READ ONLY</span>
        <span>{sourceLine == null ? 'GeneratedScene' : `Selected block · line ${sourceLine}`}</span>
      </div>
      {issueList}
      {report}
      {repairButton}
      <div className="code-editor-shell">
        <Suspense fallback={<div className="python-loading" role="status">Loading Python source…</div>}>
          <PythonSource code={code} sourceLine={sourceLine} />
        </Suspense>
      </div>
    </div>
  );
}
