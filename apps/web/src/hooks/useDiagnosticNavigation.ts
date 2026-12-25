import { useCallback, useEffect, useState, type RefObject } from 'react';
import { useReactFlow } from '@xyflow/react';
import { sameSceneRevision, type SceneRevisionIdentity } from '../sceneRevision';
import { useStudio } from '../store';
import type { ValidationIssue } from '../types';
import { validationFocusTarget, withRelatedParameters } from '../validationFocus';
import type { DockTab } from '../workspace/types';

type DiagnosticFocus = { identity: SceneRevisionIdentity; issue: ValidationIssue };

export function useDiagnosticNavigation({
  currentIdentity,
  flowCanvasRef,
  setPlayheadTime,
  setDockTab,
}: {
  currentIdentity: SceneRevisionIdentity;
  flowCanvasRef: RefObject<HTMLDivElement | null>;
  setPlayheadTime: (time: number) => void;
  setDockTab: (tab: DockTab) => void;
}) {
  const { getNode, fitView } = useReactFlow();
  const nodes = useStudio((state) => state.nodes);
  const edges = useStudio((state) => state.edges);
  const timeline = useStudio((state) => state.timeline);
  const setNodes = useStudio((state) => state.setNodes);
  const setEdges = useStudio((state) => state.setEdges);
  const setSelectedNodeId = useStudio((state) => state.setSelectedNodeId);
  const revealBlock = useStudio((state) => state.revealBlock);

  const [diagnosticFocus, setDiagnosticFocus] = useState<DiagnosticFocus | null>(null);
  const focusedIssue = sameSceneRevision(diagnosticFocus?.identity, currentIdentity) ? diagnosticFocus?.issue : undefined;

  useEffect(() => {
    if (!focusedIssue?.edgeId || focusedIssue.nodeId) return;
    const wire = flowCanvasRef.current?.querySelector<SVGElement>(
      `.react-flow__edge[data-id="${CSS.escape(focusedIssue.edgeId)}"]`,
    );
    wire?.focus({ preventScroll: true });
  }, [flowCanvasRef, focusedIssue]);

  const focusValidationIssue = useCallback((found: ValidationIssue) => {
    const issue = withRelatedParameters(found, nodes.find((node) => node.id === found.nodeId)?.data.parameters);
    const target = validationFocusTarget(issue, nodes, edges);
    // A Manim traceback can reference an event while its edit target is the source block.
    const event = issue.code.startsWith('timeline.')
      ? timeline.find((item) => item.id === issue.eventId) ?? timeline.find((item) => item.nodeId === issue.nodeId)
      : undefined;
    if (!target && !event) return;
    setDiagnosticFocus({ identity: currentIdentity, issue: event ? { ...issue, eventId: event.id } : issue });
    if (issue.start != null) setPlayheadTime(issue.start);
    if (issue.code.startsWith('timeline.')) {
      setDockTab('Timeline');
      if (event && issue.start == null) setPlayheadTime(event.start);
    }
    if (!target) return;
    setNodes(nodes.map((node) => {
      const selected = node.id === target.nodeId;
      return Boolean(node.selected) === selected ? node : { ...node, selected };
    }));
    setEdges(edges.map((edge) => {
      const selected = edge.id === target.edgeId;
      return Boolean(edge.selected) === selected ? edge : { ...edge, selected };
    }));
    setSelectedNodeId(target.nodeId);
    const connection = target.edgeId ? edges.find((edge) => edge.id === target.edgeId) : undefined;
    if (connection && getNode(connection.source) && getNode(connection.target)) {
      void fitView({ nodes: [{ id: connection.source }, { id: connection.target }], padding: 0.25, maxZoom: 1, duration: 300 });
      return;
    }
    // The canvas opens the block's chapter if it is closed, and then moves to it.
    if (target.focusNodeId) revealBlock(target.focusNodeId);
  }, [currentIdentity, edges, fitView, getNode, nodes, revealBlock, setDockTab, setEdges, setNodes, setPlayheadTime, setSelectedNodeId, timeline]);

  const focusMathField = useCallback((nodeId: string, parameter: string) => {
    focusValidationIssue({ code: 'math.focus', message: '', nodeId, parameters: [parameter] });
  }, [focusValidationIssue]);

  const clearSelection = useCallback(() => {
    const state = useStudio.getState();
    if (state.nodes.some((node) => node.selected)) {
      setNodes(state.nodes.map((node) => node.selected ? { ...node, selected: false } : node));
    }
    if (state.edges.some((edge) => edge.selected)) {
      setEdges(state.edges.map((edge) => edge.selected ? { ...edge, selected: false } : edge));
    }
    setSelectedNodeId(null);
  }, [setEdges, setNodes, setSelectedNodeId]);

  return { focusedIssue, focusValidationIssue, focusMathField, clearSelection };
}
