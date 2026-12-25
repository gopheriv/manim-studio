import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { activeSpans } from '../live/active';
import { readFollowers } from '../live/followers';
import type { Live } from '../live/LiveContext';
import { holdGraph, NOTHING_HELD, numberOf, readLiveScene, trackerMotion, type HeldValues } from '../live/scene';
import { blockTints, heldWires, wireSpans } from '../live/wires';
import type { ProjectGraph, StudioEdge, StudioNode, TimelineEvent } from '../types';
import type { PlayheadSource } from './usePlayheadTime';

type Slide = { nodeId: string; name: string; value: number };

const NO_NODES: StudioNode[] = [];

function withSlide(graph: ProjectGraph, slide: Slide | null): ProjectGraph {
  if (!slide) return graph;
  return { ...graph, nodes: graph.nodes.map((node) => node.id === slide.nodeId ? { ...node, parameters: { ...node.parameters, [slide.name]: slide.value } } : node) };
}

/**
 * Values held or dragged on top of the saved scene. They change what the stage shows and nothing else: playing, seeking
 * or opening another scene lets go of them, and only `settle` writes to the project.
 */
export function useLiveSession({ nodes, edges, timeline, duration, clock, sceneKey, graph, onCommit }: {
  nodes: StudioNode[];
  edges: StudioEdge[];
  timeline: TimelineEvent[];
  duration: number;
  clock: PlayheadSource;
  sceneKey: string;
  graph: ProjectGraph;
  onCommit: (nodeId: string, patch: Record<string, unknown>) => void;
}) {
  const [session, setSession] = useState<{ sceneKey: string; held: HeldValues; slide: Slide | null }>({ sceneKey, held: NOTHING_HELD, slide: null });
  const current = session.sceneKey === sceneKey ? session : { sceneKey, held: NOTHING_HELD, slide: null };
  const slide = current.slide && nodes.some((node) => node.id === current.slide?.nodeId) ? current.slide : null;
  const nodesRef = useRef(nodes);
  useEffect(() => { nodesRef.current = nodes; }, [nodes]);
  const slideRef = useRef(slide);
  useEffect(() => { slideRef.current = slide; }, [slide]);

  const liveNodes = useMemo(() => slide
    ? nodes.map((node) => node.id === slide.nodeId ? { ...node, data: { ...node.data, parameters: { ...node.data.parameters, [slide.name]: slide.value } } } : node)
    : nodes, [nodes, slide]);
  const scene = useMemo(() => readLiveScene(liveNodes, edges), [edges, liveNodes]);
  const held = useMemo(() => {
    const known = Object.entries(current.held).filter(([id]) => scene.trackers.some((tracker) => tracker.id === id));
    return known.length ? Object.fromEntries(known) as HeldValues : NOTHING_HELD;
  }, [current.held, scene.trackers]);
  const isHeld = held !== NOTHING_HELD;

  const hold = useCallback((trackerId: string, value: number) => {
    if (!Number.isFinite(value)) return;
    setSession((last) => ({ sceneKey, held: { ...(last.sceneKey === sceneKey ? last.held : {}), [trackerId]: Math.round(value * 100) / 100 }, slide: null }));
  }, [sceneKey]);
  const release = useCallback(() => setSession((last) => last.held === NOTHING_HELD ? last : { ...last, held: NOTHING_HELD }), []);
  const trySlide = useCallback((nodeId: string, name: string, value: number) => {
    if (!Number.isFinite(value)) return;
    setSession((last) => ({ sceneKey, held: last.sceneKey === sceneKey ? last.held : NOTHING_HELD, slide: { nodeId, name, value } }));
    slideRef.current = { nodeId, name, value };
  }, [sceneKey]);
  const settle = useCallback(() => {
    const done = slideRef.current;
    if (!done) return;
    slideRef.current = null;
    const before = numberOf(nodesRef.current.find((node) => node.id === done.nodeId), done.name, NaN);
    if (before !== done.value) onCommit(done.nodeId, { [done.name]: done.value });
    setSession((last) => ({ ...last, slide: null }));
  }, [onCommit]);

  // Playing and seeking both move the clock.
  useEffect(() => isHeld ? clock.subscribeTime(release) : undefined, [clock, isHeld, release]);

  const motions = useMemo(() => new Map(scene.trackers.map((tracker) => [tracker.id, trackerMotion(tracker.id, liveNodes, edges, timeline)])), [edges, liveNodes, scene.trackers, timeline]);
  const motionAt = useCallback((trackerId: string, time: number) => motions.get(trackerId)?.(time) ?? 0, [motions]);
  const valueAt = useCallback((trackerId: string, time: number) => held[trackerId] ?? motionAt(trackerId, time), [held, motionAt]);
  // The same colours stay the same map, so that a dragged number does not redraw every block and timeline row.
  const colours = useMemo(() => JSON.stringify([...blockTints(liveNodes, edges)]), [edges, liveNodes]);
  const tints = useMemo(() => new Map(JSON.parse(colours) as Array<[string, string]>), [colours]);
  const spans = useMemo(() => wireSpans(nodes, edges, timeline), [edges, nodes, timeline]);
  const active = useMemo(() => activeSpans(nodes, edges, timeline), [edges, nodes, timeline]);
  const carried = useMemo(() => heldWires(isHeld ? nodes : NO_NODES, edges, held), [edges, held, isHeld, nodes]);
  const followers = useMemo(() => readFollowers(liveNodes, edges, scene), [edges, liveNodes, scene]);

  const live = useMemo<Live>(() => ({
    clock, duration, nodes: liveNodes, edges, scene, followers, held, isHeld, hold, release, slide: trySlide, settle, valueAt, motionAt, tints, spans, heldWires: carried, active,
  }), [active, carried, clock, duration, edges, followers, held, hold, isHeld, liveNodes, motionAt, release, scene, settle, spans, tints, trySlide, valueAt]);

  const stageGraph = useMemo(() => holdGraph(withSlide(graph, slide), held), [graph, held, slide]);
  const variant = isHeld || slide ? JSON.stringify([held, slide]) : '';
  return { live, stageGraph, variant };
}
