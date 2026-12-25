import { Check, X } from 'lucide-react';
import type { TwinReport } from '../../types';

export default function TwinSummary({ report, onFocusNode, onDismiss }: {
  report: TwinReport;
  onFocusNode: (nodeId: string, message: string, code: string) => void;
  onDismiss: () => void;
}) {
  const errors = report.findings.filter((finding) => finding.severity === 'error').length;
  return <section className="twin-summary" aria-label="Layout check" role="status">
    <header>
      <strong>{report.passed ? <><Check size={12} /> {report.gaps.length ? 'No layout issues in what could be checked' : 'Layout check passed'}</> : `Layout check: ${errors} issue${errors === 1 ? '' : 's'} to fix`}</strong>
      <small>{report.samples} samples over {report.duration.toFixed(1)}s · {report.estimatedNodes} blocks estimated{report.gaps.length ? ` · ${report.gaps.length} unknown, look at a rendered frame` : ''}</small>
      <button type="button" className="icon-button" aria-label="Dismiss layout check" onClick={onDismiss}><X size={12} /></button>
    </header>
    {report.findings.length > 0 && <ul>{report.findings.slice(0, 6).map((finding, index) => <li key={`${finding.code}-${index}`}>
      {finding.nodeId
        ? <button type="button" className="text-button" onClick={() => onFocusNode(finding.nodeId!, finding.message, finding.code)}>
            {finding.severity === 'error' ? '●' : '○'} {finding.message}</button>
        : <span>○ {finding.message}</span>}
    </li>)}</ul>}
  </section>;
}
