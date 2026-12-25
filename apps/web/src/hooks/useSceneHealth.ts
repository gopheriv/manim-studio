import { useEffect, useMemo, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { api } from '../api';
import { findHealth, type HealthItem } from '../sceneHealth';
import type { Chapter, ComponentDefinition, FormulaEngine, ProjectGraph, RenderBackend, StudioEdge, StudioNode, TimelineEvent } from '../types';

const SETTLED_MS = 350;

/** The scene check: what the graph shows at once, and what the API finds a moment after the last edit. */
export function useSceneHealth({ revision, graph, nodes, edges, timeline, chapters, components, renderer, enabled }: {
  revision: string; graph: ProjectGraph; nodes: StudioNode[]; edges: StudioEdge[]; timeline: TimelineEvent[]; chapters: Chapter[]; components: ComponentDefinition[];
  renderer: { backend: RenderBackend; opengl: boolean; tex: boolean | null; formulas: FormulaEngine };
  enabled: boolean;
}): HealthItem[] {
  const [settled, setSettled] = useState({ revision, graph, timeline });
  useEffect(() => {
    const timer = window.setTimeout(() => setSettled({ revision, graph, timeline }), SETTLED_MS);
    return () => window.clearTimeout(timer);
    // The revision stands for the graph's content and the timeline; moving a block does not start a check.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [revision]);
  const check = useQuery({
    queryKey: ['scene-check', settled.revision],
    queryFn: () => api.validate(settled.graph, settled.timeline),
    enabled: enabled && settled.graph.nodes.length > 0,
    placeholderData: (previous) => previous,
    staleTime: Infinity,
    gcTime: 60_000,
    retry: false,
  });
  const { backend, opengl, tex, formulas } = renderer;
  return useMemo(() => {
    const known = new Set(nodes.map((node) => node.id));
    const issues = (check.data?.issues ?? []).filter((issue) => !issue.nodeId || known.has(issue.nodeId));
    return findHealth({ nodes, edges, timeline, chapters, components, issues, requirements: check.data?.requirements ?? null, renderer: { backend, opengl, tex, formulas } });
  }, [backend, chapters, check.data, components, edges, formulas, nodes, opengl, tex, timeline]);
}
