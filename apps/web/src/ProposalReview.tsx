import { useEffect, useState } from 'react';
import { api } from './api';
import type { GraphPatchOperation, GraphProposalReview } from './types';

function describe(change: GraphPatchOperation): string {
  switch (change.op) {
    case 'add_node': return `Add ${change.node.componentId} (${change.node.id})`;
    case 'remove_node': return `Remove ${change.node_id}`;
    case 'update_parameters': return `Set parameters on ${change.node_id} to ${JSON.stringify(change.parameters)}`;
    case 'connect': return `Connect ${change.edge.source}.${change.edge.sourceHandle} to ${change.edge.target}.${change.edge.targetHandle}`;
    case 'disconnect': return `Disconnect ${change.edge_id}`;
    case 'add_event': return `Schedule ${change.event.nodeId} at ${change.event.start}s for ${change.event.duration}s`;
    case 'update_timing': return `Change ${change.event.nodeId} to start at ${change.event.start}s and play for ${change.event.duration}s`;
    case 'remove_event': return `Remove timeline event ${change.event_id}`;
    case 'update_scene_settings': return `Update scene settings to ${JSON.stringify(change.scene)}`;
  }
}

export default function ProposalReview({ proposal, stale, applying, onApply, onCommit, onReject }: {
  proposal: GraphProposalReview;
  stale: boolean;
  applying: boolean;
  onApply: () => void;
  onCommit?: () => void;
  onReject: () => void;
}) {
  const [frame, setFrame] = useState<Blob | null>(null);
  const [url, setUrl] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  useEffect(() => {
    if (!frame) return;
    const next = URL.createObjectURL(frame);
    setUrl(next);
    return () => URL.revokeObjectURL(next);
  }, [frame]);

  async function preview() {
    const time = Math.max(0, ...proposal.timeline.map((event) => event.start + event.duration));
    setBusy(true);
    setError('');
    try {
      const result = await api.previewFrame(proposal.graph, proposal.timeline, proposal.scene, time);
      setFrame(result.blob);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : 'Could not preview this proposal.');
    } finally {
      setBusy(false);
    }
  }

  return <section className="proposal-review" aria-label="AI proposal review">
    <div>
      <h3>Review AI proposal</h3>
      <p>{proposal.patch.reason}</p>
      {proposal.patch.operations.length
        ? <ul aria-label="Proposed edits">{proposal.patch.operations.map((operation, index) => <li key={index}>{describe(operation)}</li>)}</ul>
        : <p>The proposal contains no changes.</p>}
      {stale && <p role="status">The scene changed. Request a new proposal to apply edits.</p>}
      <div className="proposal-actions">
        <button className="button button-primary" disabled={stale || applying || !proposal.patch.operations.length} onClick={onApply}>{applying ? 'Applying…' : 'Apply proposal'}</button>
        {onCommit && <button className="button button-outline" disabled={stale || applying || !proposal.patch.operations.length} onClick={onCommit}>Apply and save revision</button>}
        <button className="button button-outline" disabled={busy || stale} onClick={() => void preview()}>{busy ? 'Rendering candidate…' : 'Preview candidate'}</button>
        <button className="button button-quiet" disabled={applying} onClick={onReject}>Reject proposal</button>
      </div>
      {error && <p role="alert">{error}</p>}
    </div>
    {url && <img src={url} alt="Manim preview of the proposed scene" />}
  </section>;
}
