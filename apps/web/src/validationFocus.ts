import type { ValidationIssue } from './types';

type NodeRef = { id: string };
type EdgeRef = { id: string; source: string };

export type ValidationFocusTarget = {
  nodeId: string | null;
  edgeId: string | null;
  focusNodeId: string | null;
};

export function validationFocusTarget(
  issue: Pick<ValidationIssue, 'nodeId' | 'edgeId'>,
  nodes: readonly NodeRef[],
  edges: readonly EdgeRef[],
): ValidationFocusTarget | null {
  if (issue.nodeId && nodes.some((node) => node.id === issue.nodeId)) {
    return { nodeId: issue.nodeId, edgeId: null, focusNodeId: issue.nodeId };
  }
  if (issue.edgeId) {
    const edge = edges.find((candidate) => candidate.id === issue.edgeId);
    if (edge) {
      return {
        nodeId: null,
        edgeId: edge.id,
        focusNodeId: nodes.some((node) => node.id === edge.source) ? edge.source : null,
      };
    }
  }
  return null;
}
