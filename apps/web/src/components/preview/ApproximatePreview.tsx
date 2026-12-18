import { useEffect, useId, useMemo, useRef, useState, type PointerEvent as ReactPointerEvent } from 'react';
import { api } from '../../api';
import {
  buildGizmo,
  clientToScene,
  describePatch,
  dragPatch,
  ghostPaths,
  hitTestObjects,
  type Gizmo,
  type GizmoTarget,
  type Point,
} from '../../stage/gizmos';
import type { EvaluatedObject, EvaluatedScene, ProjectGraph, SceneConfig, StudioNode, TimelineEvent } from '../../types';

const placementLabels: Record<EvaluatedObject['framePlacement'], string> = {
  inside: 'Inside frame',
  crossing: 'Crosses frame edge',
  outside: 'Outside frame',
  hidden: 'Hidden',
};

const CANVAS_WIDTH = 854;
const HANDLE_PX = 5;
const HIT_TOLERANCE_PX = 6;
const DRAG_THRESHOLD_PX = 2;

type EvaluationRequest = { key: string; graph: ProjectGraph; timeline: TimelineEvent[]; scene: SceneConfig; time: number };
type Frame = { key: string; state: EvaluatedScene };
type ActiveDrag = {
  nodeId: string;
  handleId: string;
  pointerId: number;
  start: Point;
  current: Point;
  startClient: Point;
  moved: boolean;
  target: GizmoTarget;
};
type Settling = { fromKey: string; nodeId: string; paths: Point[][] };

function isDrawable(object: EvaluatedObject): boolean {
  return object.visible && object.fidelity !== 'unavailable';
}

function pathData(paths: ReadonlyArray<ReadonlyArray<Point>>, closed: boolean): string {
  return paths
    .filter((path) => path.length > 0)
    .map((path) => `M${path.map(([x, y]) => `${x.toFixed(4)} ${y.toFixed(4)}`).join('L')}${closed ? 'Z' : ''}`)
    .join(' ');
}

export default function ApproximatePreview({
  graph,
  timeline,
  scene,
  time,
  revision,
  selectedNodeId,
  nodes,
  nodeNames,
  playing = false,
  onSelect,
  onStageSelect,
  onCommitParameters,
}: {
  graph: ProjectGraph;
  timeline: TimelineEvent[];
  scene: SceneConfig;
  time: number;
  revision: string;
  selectedNodeId: string | null;
  nodes?: ReadonlyArray<StudioNode>;
  nodeNames: ReadonlyMap<string, string>;
  /** While the transport plays, evaluations run back to back instead of waiting for scrubbing to settle. */
  playing?: boolean;
  onSelect: (nodeId: string) => void;
  /** Selects the block under a stage click (null for empty space) without moving the graph canvas. */
  onStageSelect?: (nodeId: string | null) => void;
  /** Commits a gizmo drag as one undo step. */
  onCommitParameters?: (nodeId: string, patch: Record<string, unknown>) => void;
}) {
  const canvas = useRef<HTMLCanvasElement>(null);
  const overlay = useRef<SVGSVGElement>(null);
  const dialog = useRef<HTMLDialogElement>(null);
  const titleId = useId();
  const [open, setOpen] = useState(false);
  // The last evaluated frame stays on screen while the next one is fetched, so scrubbing and editing never flicker.
  const [frame, setFrame] = useState<Frame | null>(null);
  const [failure, setFailure] = useState<{ key: string; error: string } | null>(null);
  const [stageSize, setStageSize] = useState<{ width: number; height: number } | null>(null);
  const [drag, setDrag] = useState<ActiveDrag | null>(null);
  const [settling, setSettling] = useState<Settling | null>(null);
  const key = `${revision}:${time}`;
  const latestRequest = useRef<EvaluationRequest | null>(null);
  const pump = useRef<(() => void) | null>(null);

  // One evaluation in flight at a time; when it returns, the newest requested state is fetched next.
  useEffect(() => {
    let disposed = false;
    let inFlight = false;
    let requestedKey: string | null = null;
    let controller: AbortController | null = null;
    const run = () => {
      const request = latestRequest.current;
      if (disposed || inFlight || !request || request.key === requestedKey) return;
      inFlight = true;
      requestedKey = request.key;
      const current = new AbortController();
      controller = current;
      void api.evaluate(request.graph, request.timeline, request.scene, request.time, current.signal).then(
        (state) => {
          if (current.signal.aborted) return;
          setFrame({ key: request.key, state });
          setFailure(null);
        },
        (error: unknown) => {
          if (current.signal.aborted) return;
          setFailure({ key: request.key, error: error instanceof Error ? error.message : 'Could not evaluate this scene.' });
        },
      ).finally(() => {
        inFlight = false;
        if (!current.signal.aborted) run();
      });
    };
    pump.current = run;
    return () => {
      disposed = true;
      controller?.abort();
      pump.current = null;
    };
  }, []);

  useEffect(() => {
    latestRequest.current = { key, graph, timeline, scene, time };
    const timer = setTimeout(() => pump.current?.(), playing ? 0 : 90);
    return () => clearTimeout(timer);
  }, [graph, key, playing, scene, time, timeline]);

  const state = frame?.state;
  const drawable = Boolean(state?.objects.some(isDrawable));
  const draggedNodeId = drag?.moved ? drag.nodeId : settling && settling.fromKey === frame?.key ? settling.nodeId : null;

  useEffect(() => {
    const target = canvas.current;
    if (!target || !state || !drawable) return;
    const context = target.getContext('2d');
    if (!context) return;
    target.width = CANVAS_WIDTH;
    target.height = Math.max(1, Math.round(CANVAS_WIDTH * state.frameHeight / state.frameWidth));
    context.setTransform(1, 0, 0, 1, 0, 0);
    context.fillStyle = state.background;
    context.fillRect(0, 0, target.width, target.height);
    const scale = target.width / state.frameWidth;
    context.translate(target.width / 2, target.height / 2);
    context.scale(scale, -target.height / state.frameHeight);
    context.lineWidth = 3 / scale;
    for (const object of state.objects) {
      if (!isDrawable(object)) continue;
      // The object being dragged is dimmed under its ghost; frozen objects fade; approximate ones are dashed.
      const alpha = (object.nodeId === draggedNodeId ? 0.3 : 1) * (object.fidelity === 'frozen' ? 0.55 : 1);
      context.fillStyle = object.color;
      context.strokeStyle = object.color;
      context.setLineDash(object.fidelity === 'approximate' ? [10 / scale, 7 / scale] : []);
      context.beginPath();
      for (const path of object.paths) {
        path.forEach(([x, y], index) => { if (index === 0) context.moveTo(x, y); else context.lineTo(x, y); });
        if (object.closed) context.closePath();
      }
      context.globalAlpha = object.fillOpacity * alpha;
      context.fill();
      context.globalAlpha = object.strokeOpacity * alpha;
      context.stroke();
    }
    context.globalAlpha = 1;
    context.setLineDash([]);
  }, [draggedNodeId, drawable, state]);

  useEffect(() => {
    if (open && !dialog.current?.open) dialog.current?.showModal();
  }, [open]);

  // Handle sizes and hit tolerance follow the on-screen size of the stage.
  useEffect(() => {
    const element = overlay.current;
    if (!element || typeof ResizeObserver === 'undefined') return;
    const observer = new ResizeObserver(([entry]) => {
      const { width, height } = entry.contentRect;
      setStageSize((previous) => (previous?.width === width && previous.height === height ? previous : { width, height }));
    });
    observer.observe(element);
    return () => observer.disconnect();
  }, [drawable]);

  const dragging = drag !== null;
  useEffect(() => {
    if (!dragging) return;
    const cancel = (event: KeyboardEvent) => {
      if (event.key !== 'Escape') return;
      event.preventDefault();
      event.stopPropagation();
      setDrag(null);
    };
    window.addEventListener('keydown', cancel, true);
    return () => window.removeEventListener('keydown', cancel, true);
  }, [dragging]);

  const nodeById = useMemo(() => new Map((nodes ?? []).map((node) => [node.id, node])), [nodes]);
  const targetFor = (nodeId: string | null): GizmoTarget | null => {
    if (!nodeId || !state) return null;
    const node = nodeById.get(nodeId);
    const object = state.objects.find((item) => item.nodeId === nodeId);
    return node && object ? { componentId: node.data.componentId, parameters: node.data.parameters, object } : null;
  };
  const selectedTarget = targetFor(selectedNodeId);
  const gizmo: Gizmo | null = selectedTarget && onCommitParameters ? buildGizmo(selectedTarget) : null;

  const pixelsPerUnit = state && stageSize
    ? Math.min(stageSize.width / state.frameWidth, stageSize.height / state.frameHeight)
    : state ? CANVAS_WIDTH / state.frameWidth / 2 : 1;
  const unit = pixelsPerUnit > 0 ? 1 / pixelsPerUnit : 0.02;

  const scenePoint = (event: ReactPointerEvent<SVGElement>): Point | null => {
    const element = overlay.current;
    if (!element || !state) return null;
    const rect = element.getBoundingClientRect();
    return clientToScene(event.clientX, event.clientY, rect, state.frameWidth, state.frameHeight);
  };

  const beginDrag = (event: ReactPointerEvent<SVGElement>, target: GizmoTarget, handleId: string, start: Point) => {
    overlay.current?.setPointerCapture?.(event.pointerId);
    setDrag({
      nodeId: target.object.nodeId,
      handleId,
      pointerId: event.pointerId,
      start,
      current: start,
      startClient: [event.clientX, event.clientY],
      moved: false,
      target,
    });
  };

  const onStagePointerDown = (event: ReactPointerEvent<SVGSVGElement>) => {
    if (event.button !== 0 || !state) return;
    const point = scenePoint(event);
    if (!point) return;
    const hit = hitTestObjects(state.objects, point, HIT_TOLERANCE_PX * unit);
    if (hit !== selectedNodeId) onStageSelect?.(hit);
    const target = targetFor(hit);
    const hitGizmo = target && onCommitParameters ? buildGizmo(target) : null;
    if (target && hitGizmo?.movable) {
      event.preventDefault();
      beginDrag(event, target, 'move', point);
    }
  };

  const onHandlePointerDown = (event: ReactPointerEvent<SVGElement>, handleId: string) => {
    if (event.button !== 0 || !selectedTarget) return;
    event.preventDefault();
    event.stopPropagation();
    const point = scenePoint(event);
    if (point) beginDrag(event, selectedTarget, handleId, point);
  };

  const onStagePointerMove = (event: ReactPointerEvent<SVGSVGElement>) => {
    if (!drag || event.pointerId !== drag.pointerId) return;
    const point = scenePoint(event);
    if (!point) return;
    const moved = drag.moved
      || Math.hypot(event.clientX - drag.startClient[0], event.clientY - drag.startClient[1]) > DRAG_THRESHOLD_PX;
    setDrag({ ...drag, current: point, moved });
  };

  const finishDrag = (event: ReactPointerEvent<SVGSVGElement>, commit: boolean) => {
    if (!drag || event.pointerId !== drag.pointerId) return;
    if (overlay.current?.hasPointerCapture?.(event.pointerId)) overlay.current.releasePointerCapture(event.pointerId);
    const patch = commit && drag.moved ? dragPatch(drag.target, drag) : null;
    if (patch && frame) {
      setSettling({ fromKey: frame.key, nodeId: drag.nodeId, paths: ghostPaths(drag.target, drag) });
      onCommitParameters?.(drag.nodeId, patch);
    }
    setDrag(null);
  };

  const livePatch = drag?.moved ? dragPatch(drag.target, drag) : null;
  const ghost = drag?.moved
    ? ghostPaths(drag.target, drag)
    : settling && settling.fromKey === frame?.key ? settling.paths : null;
  const ghostClosed = drag?.target.object.closed ?? true;

  const showError = failure && failure.key === key && !open;
  if (!frame && !failure && !open) return <div className="preview-empty" role="status">Evaluating approximate state…</div>;
  if ((showError || (!frame && failure)) && !open) {
    return <div className="preview-empty" role="status"><strong>Preview unavailable</strong><span>{failure?.error}</span></div>;
  }
  const warnings = [...new Set(state?.warnings.map((warning) => warning.message))];
  if (state && !drawable && (!state.supported || state.warnings.length > 0) && !open) {
    return <div className="preview-empty" role="status"><strong>Manim preview required</strong>
      {warnings.slice(0, 3).map((warning) => <span key={warning}>{warning}</span>)}
      <span>Use Preview frame to render this scene.</span>
    </div>;
  }
  const partial = Boolean(state && drawable && (state.partial || !state.supported || state.warnings.length > 0));
  const reducedObjects = state?.objects.filter((object) => object.fidelity && object.fidelity !== 'exact').length ?? 0;
  const updating = frame !== null && frame.key !== key;
  const affected = state?.objects.filter((object) => object.framePlacement === 'crossing' || object.framePlacement === 'outside') ?? [];
  const selected = state?.objects.find((object) => object.nodeId === selectedNodeId);
  const rows = selected && !affected.includes(selected) ? [selected, ...affected] : affected;
  const readout = drag?.moved
    ? describePatch(livePatch, drag.handleId)
    : gizmo
      ? `${nodeNames.get(gizmo.nodeId) ?? gizmo.nodeId} · ${gizmo.handles.length ? 'drag a handle to edit' : 'selected'}`
      : null;

  return <>
    {state && drawable && <div
      className={`approximate-preview${updating ? ' is-updating' : ''}${drag?.moved ? ' is-dragging' : ''}`}
      aria-label="Approximate scene preview"
    >
      <canvas ref={canvas} aria-label={`Approximate geometry at ${state.time.toFixed(2)} seconds`} />
      <svg
        ref={overlay}
        className="stage-overlay"
        role="group"
        aria-label="Stage selection and handles"
        viewBox={`${-state.frameWidth / 2} ${-state.frameHeight / 2} ${state.frameWidth} ${state.frameHeight}`}
        preserveAspectRatio="xMidYMid meet"
        onPointerDown={onStagePointerDown}
        onPointerMove={onStagePointerMove}
        onPointerUp={(event) => finishDrag(event, true)}
        onPointerCancel={(event) => finishDrag(event, false)}
        onLostPointerCapture={(event) => { if (drag && event.pointerId === drag.pointerId) setDrag(null); }}
      >
        <g transform="scale(1 -1)">
          {gizmo && <>
            <rect
              className="stage-gizmo-bounds"
              x={gizmo.bounds[0]}
              y={gizmo.bounds[1]}
              width={Math.max(0, gizmo.bounds[2] - gizmo.bounds[0])}
              height={Math.max(0, gizmo.bounds[3] - gizmo.bounds[1])}
              vectorEffect="non-scaling-stroke"
            />
            {ghost && ghost.length > 0 && (
              <path className="stage-gizmo-ghost" d={pathData(ghost, ghostClosed && gizmo.shape !== 'line'
                && gizmo.shape !== 'arrow' && gizmo.shape !== 'vector')} vectorEffect="non-scaling-stroke" />
            )}
            {gizmo.handles.map((handle) => (
              <circle
                key={handle.id}
                className={`stage-gizmo-handle handle-${handle.kind}${drag?.handleId === handle.id ? ' active' : ''}`}
                cx={handle.point[0]}
                cy={handle.point[1]}
                r={(handle.kind === 'move' ? HANDLE_PX + 1 : HANDLE_PX) * unit}
                vectorEffect="non-scaling-stroke"
                aria-label={handle.label}
                onPointerDown={(event) => onHandlePointerDown(event, handle.id)}
              >
                <title>{handle.label}</title>
              </circle>
            ))}
          </>}
          {!gizmo && ghost && ghost.length > 0 && (
            <path className="stage-gizmo-ghost" d={pathData(ghost, ghostClosed)} vectorEffect="non-scaling-stroke" />
          )}
        </g>
      </svg>
      {readout && <span className="stage-readout" role="status" aria-live="polite">{readout}</span>}
      {partial && (
        <span
          className="approximate-fidelity"
          title={warnings.length ? warnings.join('\n') : 'Some objects are approximated.'}
        >
          Partial{warnings.length ? ` · ${warnings.length} need${warnings.length === 1 ? 's' : ''} Manim` : ''}
        </span>
      )}
      {!partial && reducedObjects > 0 && (
        <span className="approximate-fidelity" title="Dashed objects are approximated; faded objects are frozen.">
          {reducedObjects} approximated
        </span>
      )}
      <span className="approximate-time">{state.time.toFixed(2)}s · Approximate geometry</span>
      <button type="button" className="text-button approximate-framing" onClick={() => setOpen(true)}>
        Framing{affected.length ? ` (${affected.length})` : ''}
      </button>
    </div>}
    <dialog ref={dialog} className="visual-checks-dialog" aria-labelledby={titleId} onClose={() => setOpen(false)}>
      <div className="visual-checks-heading">
        <h2 id={titleId}>Approximate framing</h2>
        <button type="button" className="button button-outline compact" onClick={() => dialog.current?.close()}>Close</button>
      </div>
      {!frame && <p role="status">Evaluating approximate state…</p>}
      {frame && !drawable && <p role="status">{failure?.error ?? 'Use Preview frame for this scene.'}</p>}
      {state && drawable && <>
        <p>Geometry bounds at {state.time.toFixed(2)}s · {state.frameWidth.toFixed(2)} × {state.frameHeight.toFixed(2)} scene units</p>
        {rows.length ? <ul className="visual-findings" aria-label="Object framing">
          {rows.map((object) => <li key={object.nodeId}>
            <button type="button" className="button button-outline compact" onClick={() => {
              dialog.current?.close();
              onSelect(object.nodeId);
            }}>Select {nodeNames.get(object.nodeId) ?? object.nodeId}</button>
            <div className="approximate-framing-result"><strong>{placementLabels[object.framePlacement]}</strong>
              <small>{object.nodeId}</small></div>
          </li>)}
        </ul> : <p>No evaluated objects extend outside the frame at this time.</p>}
      </>}
    </dialog>
  </>;
}
