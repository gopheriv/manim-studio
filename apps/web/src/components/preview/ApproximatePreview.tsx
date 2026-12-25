import { useEffect, useId, useMemo, useRef, useState, type PointerEvent as ReactPointerEvent, type ReactNode } from 'react';
import { usePlayheadTime, type PlayheadSource } from '../../hooks/usePlayheadTime';
import { api, browserAccountId } from '../../api';
import { showFrame } from '../../stage/shownFrame';
import { StageFrameBuffer, stageKey, type StageFrame, type StageFailure } from './stageFrameBuffer';
import {
  buildGizmo,
  clientToScene,
  describeChange,
  dragChange,
  ghostPaths,
  hitTestObjects,
  movedPaths,
  type Gizmo,
  type GizmoTarget,
  type Point,
  type StageChange,
} from '../../stage/gizmos';
import { arrange, type Arrangement } from '../../stage/arrange';
import { NO_LINES, snapLines, snapMove, unionBounds, type Guide, type SnapLines } from '../../stage/snapping';
import { axesScale, isAxes, SCENE_SCALE, type StageScale } from '../../live/axes';
import type { EvaluatedObject, EvaluatedScene, ProjectGraph, SceneConfig, StudioNode, TimelineEvent } from '../../types';
import { useLive } from '../../live/LiveContext';
import { ArrangeToolbar } from '../stage/ArrangeToolbar';
import { StageInstruments } from '../stage/StageInstruments';
import { StageRig } from '../stage/StageRig';

const placementLabels: Record<EvaluatedObject['framePlacement'], string> = {
  inside: 'Inside frame',
  crossing: 'Crosses frame edge',
  outside: 'Outside frame',
  hidden: 'Hidden',
};

const CANVAS_WIDTH = 1422;
/** Lines keep the thickness they have in an 854 px wide render. */
const LINE_SCALE = CANVAS_WIDTH / 854;
const BRACKET_ROOM = 0.14;
const HANDLE_PX = 5;
const HIT_TOLERANCE_PX = 6;
const DRAG_THRESHOLD_PX = 2;
const SNAP_PX = 6;

type ActiveDrag = {
  nodeId: string;
  handleId: string;
  pointerId: number;
  start: Point;
  current: Point;
  startClient: Point;
  moved: boolean;
  target: GizmoTarget;
  /** Other selected objects, which move along. */
  along: GizmoTarget[];
  lines: SnapLines;
  guides: Guide[];
  /** Alt is held: nothing snaps. */
  free: boolean;
};
/** What was just dropped, shown until the first frame that has it. */
type Settling = { from: EvaluatedScene; nodeIds: ReadonlySet<string>; paths: Point[][] };
const NOBODY: ReadonlySet<string> = new Set();

/** How a drag changes every object it moves. */
function changesOf(drag: ActiveDrag): Map<string, StageChange> {
  const targets = drag.handleId === 'move' ? [drag.target, ...drag.along] : [drag.target];
  return new Map(targets.flatMap((target) => {
    const change = dragChange(target, drag);
    return change ? [[target.object.nodeId, change] as const] : [];
  }));
}

function ghostsOf(drag: ActiveDrag): Point[][] {
  const by: Point = [drag.current[0] - drag.start[0], drag.current[1] - drag.start[1]];
  return [...ghostPaths(drag.target, drag), ...(drag.handleId === 'move' ? drag.along.flatMap(({ object }) => movedPaths(object, by)) : [])];
}

function isDrawable(object: EvaluatedObject): boolean {
  return object.visible && object.fidelity !== 'unavailable';
}

function pathData(paths: ReadonlyArray<ReadonlyArray<Point>>, closed: boolean): string {
  return paths
    .filter((path) => path.length > 0)
    .map((path) => `M${path.map(([x, y]) => `${x.toFixed(4)} ${y.toFixed(4)}`).join('L')}${closed ? 'Z' : ''}`)
    .join(' ');
}

/** Corner marks around an object, a little outside its bounds. */
function brackets([left, bottom, right, top]: readonly [number, number, number, number]): string {
  const [x0, y0, x1, y1] = [left - BRACKET_ROOM, bottom - BRACKET_ROOM, right + BRACKET_ROOM, top + BRACKET_ROOM];
  const k = Math.min(0.22, (x1 - x0) / 3, (y1 - y0) / 3);
  return `M${x0} ${y0 + k}V${y0}H${x0 + k}M${x1 - k} ${y0}H${x1}V${y0 + k}M${x1} ${y1 - k}V${y1}H${x1 - k}M${x0 + k} ${y1}H${x0}V${y1 - k}`;
}

export default function ApproximatePreview({
  graph,
  timeline,
  scene,
  transport,
  duration,
  revision,
  variant = '',
  content = revision,
  selectedNodeId,
  nodes,
  nodeNames,
  playing = false,
  onSelect,
  onStageSelect,
  onCommitChanges,
}: {
  graph: ProjectGraph;
  timeline: TimelineEvent[];
  scene: SceneConfig;
  transport: PlayheadSource;
  duration: number;
  revision: string;
  /** What `graph` differs in from the saved scene while a value is held or dragged. */
  variant?: string;
  /** The revision of `graph` itself, which is `revision` unless a value is held or dragged. */
  content?: string;
  selectedNodeId: string | null;
  nodes?: ReadonlyArray<StudioNode>;
  nodeNames: ReadonlyMap<string, string>;
  /** While the transport plays, evaluations run back to back instead of waiting for scrubbing to settle. */
  playing?: boolean;
  onSelect: (nodeId: string) => void;
  /** Selects the block under a stage click (null for empty space) without moving the graph canvas. `add` keeps the others. */
  onStageSelect?: (nodeId: string | null, add?: boolean) => void;
  /** Commits a drag or an alignment as one undo step. */
  onCommitChanges?: (changes: ReadonlyMap<string, StageChange>) => void;
}) {
  const time = usePlayheadTime(transport);
  const canvas = useRef<HTMLCanvasElement>(null);
  const overlay = useRef<SVGSVGElement>(null);
  const dialog = useRef<HTMLDialogElement>(null);
  const titleId = useId();
  const [open, setOpen] = useState(false);
  // The last evaluated frame stays on screen while the next one is fetched, so scrubbing and editing never flicker.
  const [lastFrame, setFrame] = useState<StageFrame | null>(null);
  const [lastFailure, setFailure] = useState<StageFailure | null>(null);
  const scope = JSON.stringify([browserAccountId(), revision]);
  const evaluated = JSON.stringify([browserAccountId(), content]);
  // Do not display or interact with another account/scene revision, even for one render. A dragged value that was
  // just saved is the same scene as the one already on screen, so that frame stays.
  const frame = lastFrame && (lastFrame.scope === scope || lastFrame.content === evaluated) ? lastFrame : null;
  const failure = lastFailure?.scope === scope ? lastFailure : null;
  const [stageSize, setStageSize] = useState<{ width: number; height: number } | null>(null);
  const [drag, setDrag] = useState<ActiveDrag | null>(null);
  const [settling, setSettling] = useState<Settling | null>(null);
  const key = stageKey(time, playing, scene, variant);
  const buffer = useRef<StageFrameBuffer | null>(null);
  useEffect(() => {
    const session = new StageFrameBuffer(api, (next) => { setFrame(next); setFailure(null); }, setFailure);
    buffer.current = session;
    return () => { session.dispose(); buffer.current = null; };
  }, []);
  useEffect(() => {
    buffer.current?.update({ scope, graph, timeline, scene, time, duration, playing, variant, content: evaluated });
  }, [duration, evaluated, graph, playing, scene, scope, time, timeline, variant]);

  const state = frame?.state;
  const drawable = Boolean(state?.objects.some(isDrawable));
  useEffect(() => { showFrame(state ?? null); }, [state]);
  useEffect(() => () => showFrame(undefined), []);
  const dragged = useMemo<ReadonlySet<string>>(() => drag?.moved ? new Set([drag.nodeId, ...drag.along.map(({ object }) => object.nodeId)])
    : settling && settling.from === state ? settling.nodeIds : NOBODY, [drag, settling, state]);
  const draggedIds = [...dragged].join('\n');

  useEffect(() => {
    const target = canvas.current;
    if (!target || !state) return;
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
    const dimmed = new Set(draggedIds.split('\n'));
    for (const object of state.objects) {
      if (!isDrawable(object)) continue;
      // The object being dragged is dimmed under its ghost; frozen objects fade; approximate ones are dashed.
      const alpha = (dimmed.has(object.nodeId) ? 0.3 : 1) * (object.fidelity === 'frozen' ? 0.55 : 1);
      context.fillStyle = object.color;
      context.strokeStyle = object.color;
      context.lineWidth = ((object.wire ? 1.5 : 3) * LINE_SCALE) / scale;
      context.setLineDash(object.fidelity === 'approximate' && !object.wire ? [(10 * LINE_SCALE) / scale, (7 * LINE_SCALE) / scale] : []);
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
  }, [draggedIds, state]);

  useEffect(() => {
    if (open && !dialog.current?.open) dialog.current?.showModal();
  }, [open]);

  // Before the first object appears the stage is an empty frame, not a blank panel.
  const shown = state !== undefined;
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
  }, [shown]);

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
    return node && object ? { componentId: node.data.componentId, parameters: node.data.parameters, placement: node.data.placement, object,
      follows: Object.keys(node.data.bindings ?? {}).some((key) => key !== 'color') } : null;
  };
  const selectedTarget = targetFor(selectedNodeId);
  // Points and secants on a curve have their own handles (StageInstruments).
  const live = useLive();
  const follower = live?.followers.find((item) => item.id === selectedNodeId);
  const axesNode = nodes?.find((node) => isAxes(node.data.componentId));
  const axesObject = state?.objects.find((object) => object.nodeId === axesNode?.id);
  const axesKey = axesObject ? axesObject.transform.join(',') : '';
  const scale = useMemo<StageScale>(() => (axesObject && axesScale(axesNode, axesObject)) || SCENE_SCALE,
    // eslint-disable-next-line react-hooks/exhaustive-deps -- every frame brings a new object; only its placement matters.
    [axesKey, axesNode]);
  const rides = Boolean(follower && scale.axes);
  // Several selected objects have one frame around them and move together.
  const chosen = (nodes ?? []).flatMap((node) => {
    const target = node.selected ? targetFor(node.id) : null;
    return target && isDrawable(target.object) ? [target] : [];
  });
  const several = chosen.length > 1;

  const pixelsPerUnit = state && stageSize
    ? Math.min(stageSize.width / state.frameWidth, stageSize.height / state.frameHeight)
    : state ? CANVAS_WIDTH / state.frameWidth / 2 : 1;
  const unit = pixelsPerUnit > 0 ? 1 / pixelsPerUnit : 0.02;
  const gizmo: Gizmo | null = selectedTarget && !several && !rides && onCommitChanges ? buildGizmo(selectedTarget, unit) : null;
  const canMove = (target: GizmoTarget) => Boolean(buildGizmo(target)?.movable);

  const scenePoint = (event: ReactPointerEvent<SVGElement>): Point | null => {
    const element = overlay.current;
    if (!element || !state) return null;
    const rect = element.getBoundingClientRect();
    return clientToScene(event.clientX, event.clientY, rect, state.frameWidth, state.frameHeight);
  };

  const beginDrag = (event: ReactPointerEvent<SVGElement>, target: GizmoTarget, handleId: string, start: Point) => {
    overlay.current?.setPointerCapture?.(event.pointerId);
    const along = handleId === 'move' && chosen.some(({ object }) => object.nodeId === target.object.nodeId)
      ? chosen.filter((item) => item.object.nodeId !== target.object.nodeId && canMove(item)) : [];
    const moving = new Set([target, ...along].map(({ object }) => object.nodeId));
    setDrag({
      along,
      lines: state ? snapLines(state.objects, moving, axesNode && moving.has(axesNode.id) ? SCENE_SCALE : scale, [state.frameWidth, state.frameHeight]) : NO_LINES,
      guides: [],
      free: event.altKey,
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
    if (event.shiftKey) {
      if (hit) onStageSelect?.(hit, true);
      return;
    }
    const together = several && chosen.some(({ object }) => object.nodeId === hit);
    if (!together && (hit !== selectedNodeId || several)) onStageSelect?.(hit);
    const target = targetFor(hit);
    if (target && onCommitChanges && canMove(target)) {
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
    const free = event.altKey;
    const reach = free ? 0 : SNAP_PX * unit;
    const kind = drag.handleId.split(':')[0];
    let current = point;
    let guides: Guide[] = [];
    if (reach > 0 && kind === 'move') {
      const box = unionBounds([drag.target, ...drag.along].map(({ object }) => object.bounds))!;
      const snapped = snapMove(box, [point[0] - drag.start[0], point[1] - drag.start[1]], drag.lines, reach);
      current = [drag.start[0] + snapped.delta[0], drag.start[1] + snapped.delta[1]];
      guides = snapped.guides;
    } else if (reach > 0 && ['start', 'end', 'tip', 'vertex'].includes(kind)) {
      const snapped = snapMove([...point, ...point] as [number, number, number, number], [0, 0], drag.lines, reach);
      current = [point[0] + snapped.delta[0], point[1] + snapped.delta[1]];
      guides = snapped.guides;
    }
    setDrag({ ...drag, current, guides, free, moved });
  };

  const finishDrag = (event: ReactPointerEvent<SVGSVGElement>, commit: boolean) => {
    if (!drag || event.pointerId !== drag.pointerId) return;
    if (overlay.current?.hasPointerCapture?.(event.pointerId)) overlay.current.releasePointerCapture(event.pointerId);
    const changes = commit && drag.moved ? changesOf(drag) : null;
    if (changes?.size && frame) {
      setSettling({ from: frame.state, nodeIds: new Set(changes.keys()), paths: ghostsOf(drag) });
      onCommitChanges?.(changes);
    } else if (commit && !drag.moved && several && !event.shiftKey) {
      onStageSelect?.(drag.nodeId);
    }
    setDrag(null);
  };

  const line = (how: Arrangement) => {
    const boxes = chosen.filter(canMove);
    const moves = arrange(how, boxes.map(({ object }) => ({ id: object.nodeId, bounds: object.bounds })));
    onCommitChanges?.(new Map(boxes.flatMap((target) => {
      const by = moves.get(target.object.nodeId);
      const change = by && (Math.abs(by[0]) > 5e-4 || Math.abs(by[1]) > 5e-4) ? dragChange(target, { handleId: 'move', start: [0, 0], current: by }) : null;
      return change ? [[target.object.nodeId, change] as const] : [];
    })));
  };

  const ghost = drag?.moved
    ? ghostsOf(drag)
    : settling && settling.from === state ? settling.paths : null;
  const ghostClosed = drag?.target.object.closed ?? true;

  const showError = failure && failure.key === key && !open;
  const message = (body: ReactNode) => <StageRig frameWidth={scene.frameWidth} frameHeight={scene.frameHeight} scale={SCENE_SCALE} background={scene.background}>{body}</StageRig>;
  if (!frame && !failure && !open) return message(<div className="preview-empty is-late" role="status">Evaluating approximate state…</div>);
  if ((showError || (!frame && failure)) && !open) {
    return message(<div className="preview-empty" role="status"><strong>Preview unavailable</strong><span>{failure?.error}</span></div>);
  }
  const warnings = [...new Set(state?.warnings.map((warning) => warning.message))];
  if (state && !drawable && (!state.supported || state.warnings.length > 0) && !open) {
    return message(<div className="preview-empty" role="status"><strong>Manim preview required</strong>
      {warnings.slice(0, 3).map((warning) => <span key={warning}>{warning}</span>)}
      <span>Use Preview frame to render this scene.</span>
    </div>);
  }
  const partial = Boolean(state && drawable && (state.partial || !state.supported || state.warnings.length > 0));
  const reducedObjects = state?.objects.filter((object) => object.fidelity && object.fidelity !== 'exact').length ?? 0;
  const updating = frame !== null && frame.key !== key;
  const affected = state?.objects.filter((object) => object.framePlacement === 'crossing' || object.framePlacement === 'outside') ?? [];
  const selected = state?.objects.find((object) => object.nodeId === selectedNodeId);
  const rows = selected && !affected.includes(selected) ? [selected, ...affected] : affected;
  const readout = drag?.moved
    ? drag.along.length ? `Δx ${(drag.current[0] - drag.start[0]).toFixed(2)} · Δy ${(drag.current[1] - drag.start[1]).toFixed(2)}` : describeChange(dragChange(drag.target, drag), drag.handleId)
    : null;
  const marked = drag?.moved ? null : several ? unionBounds(chosen.map(({ object }) => object.bounds)) : selected && isDrawable(selected) && !rides ? selected.bounds : null;
  // The numbers stay beside the pointer, on the side where there is room.
  const readoutAt = drag && state ? { left: `${(drag.current[0] / state.frameWidth + .5) * 100}%`, top: `${(.5 - drag.current[1] / state.frameHeight) * 100}%`,
    transform: `translate(${drag.current[0] > state.frameWidth / 4 ? 'calc(-100% - 12px)' : '12px'}, ${drag.current[1] < -state.frameHeight / 3 ? 'calc(-100% - 10px)' : '12px'})` } : undefined;

  return <>
    {state && <StageRig frameWidth={state.frameWidth} frameHeight={state.frameHeight} scale={scale} background={state.background}><div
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
          {marked && <path className="bracket" d={brackets(marked)} vectorEffect="non-scaling-stroke" />}
          {several && !drag?.moved && chosen.map(({ object: { nodeId, bounds: [left, bottom, right, top] } }) => (
            <rect key={nodeId} className="stage-chosen" x={left} y={bottom} width={right - left} height={top - bottom} vectorEffect="non-scaling-stroke" />
          ))}
          {drag?.moved && drag.guides.map(({ axis, at }) => (
            <path key={axis} className="stage-snap" d={axis === 'x' ? `M${at} ${-state.frameHeight / 2}V${state.frameHeight / 2}` : `M${-state.frameWidth / 2} ${at}H${state.frameWidth / 2}`} vectorEffect="non-scaling-stroke" />
          ))}
          {gizmo && <>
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
                r={(handle.kind === 'move' ? HANDLE_PX + 1 : handle.kind === 'rotate' ? HANDLE_PX - 1 : HANDLE_PX) * unit}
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
      <StageInstruments state={state} selectedNodeId={selectedNodeId} onSelect={onStageSelect} />
      {readout && <span className="stage-readout" style={readoutAt} role="status" aria-live="polite">{readout}</span>}
    </div></StageRig>}
    {several && !drag?.moved && onCommitChanges && <ArrangeToolbar count={chosen.length} movable={chosen.filter(canMove).length} onArrange={line} />}
    {state && <div className="stage-notes">
      <span className="approximate-time">{state.time.toFixed(2)}s · Approximate geometry</span>
      {partial && (
        <span
          className="approximate-fidelity"
          title={warnings.length ? warnings.join('\n') : 'Some objects are approximated.'}
        >
          Partial{warnings.length ? ` · ${warnings.length} need${warnings.length === 1 ? 's' : ''} Manim` : ''}
        </span>
      )}
      {!partial && reducedObjects > 0 && (
        <span className="approximate-fidelity" title="Dashed objects are approximated, 3D objects are shown by their lines, and faded objects are frozen.">
          {reducedObjects} approximated
        </span>
      )}
      <button type="button" className="link approximate-framing" onClick={() => setOpen(true)}>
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
