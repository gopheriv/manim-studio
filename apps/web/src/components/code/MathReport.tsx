import type { MathFinding } from '../../types';

export default function MathReport({ findings, onSelect }: {
  findings?: MathFinding[];
  onSelect?: (nodeId: string, parameter: 'expected' | 'expression' | 'at_x') => void;
}) {
  if (!findings?.length) return null;
  return <section className="math-report" aria-label="Mathematical verification">
    <h3>Mathematical verification</h3>
    {findings.map((finding, index) => {
      const nodeId = finding.nodeId;
      const sourceNodeId = finding.sourceNodeId;
      const name = finding.property.replaceAll('_', ' ');
      return <article key={nodeId ?? index} className="math-finding">
        <div className="math-finding-heading">
          <strong className={`math-status math-${finding.status}`}>{finding.status}</strong>
          {nodeId && onSelect
            ? <button className="text-button" type="button"
                onClick={() => onSelect(nodeId, finding.property === 'tangent_alignment' ? 'at_x' : 'expected')}>{name}</button>
            : <span>{name}</span>}
          {sourceNodeId && onSelect && <button className="text-button" type="button"
            onClick={() => onSelect(sourceNodeId, 'expression')}>Inspect input</button>}
          {finding.override && <span>Override enabled</span>}
          {finding.method === 'numerical_tolerance' && <span>Numerical check</span>}
        </div>
        <div>{finding.message}</div>
        <div><code>{finding.expression}</code> · Expected <code>{finding.expected}</code></div>
        {finding.counterexample && <div className="math-witness">{finding.counterexample}</div>}
        {!!finding.assumptions.length && <small>{finding.assumptions.join(' · ')}</small>}
      </article>;
    })}
  </section>;
}
