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
const PLACE = ['x', 'y', 'direction', 'buff'];
const SIZE = ['font_size', 'radius', 'side', 'width', 'height', 'x_length', 'scale'];
const RELATED: ReadonlyArray<[RegExp, readonly string[]]> = [
  [/\.(label_small|too_small|unexpected_scale)$/, SIZE],
  [/\.label_low_contrast$/, ['color']],
  [/\.(offscreen|clipped|overlap|frame_edge|possible_clipping|label_clipping|label_overlap|layout_shift|object_framing)$/, PLACE],
];

/** A finding about the picture names a block. These are the parameters of that block which most likely settle it. */
export function withRelatedParameters<T extends Pick<ValidationIssue, 'code' | 'parameters'>>(issue: T, parameters: Record<string, unknown> | undefined): T & Pick<ValidationIssue, 'parameters'> {
  if (issue.parameters?.length || !parameters) return issue;
  const related = RELATED.find(([code]) => code.test(issue.code))?.[1].filter((name) => name in parameters).slice(0, 2);
  return related?.length ? { ...issue, parameters: related } : issue;
}
