import { useEffect, useId, useRef, useState } from 'react';
import { api } from '../../api';
import type { EvaluatedScene, ProjectGraph, SceneConfig, TimelineEvent } from '../../types';

const placementLabels: Record<EvaluatedScene['objects'][number]['framePlacement'], string> = {
  inside: 'Inside frame',
  crossing: 'Crosses frame edge',
  outside: 'Outside frame',
  hidden: 'Hidden',
};

export default function ApproximatePreview({ graph, timeline, scene, time, revision, selectedNodeId, nodeNames, onSelect }: {
  graph: ProjectGraph;
  timeline: TimelineEvent[];
  scene: SceneConfig;
  time: number;
  revision: string;
  selectedNodeId: string | null;
  nodeNames: ReadonlyMap<string, string>;
  onSelect: (nodeId: string) => void;
}) {
  const canvas = useRef<HTMLCanvasElement>(null);
  const dialog = useRef<HTMLDialogElement>(null);
  const titleId = useId();
  const [open, setOpen] = useState(false);
  const [response, setResponse] = useState<{ key: string; state?: EvaluatedScene; error?: string } | null>(null);
  const key = `${revision}:${time}`;
  const current = response?.key === key ? response : null;
  useEffect(() => {
    const controller = new AbortController();
    const timer = setTimeout(() => {
      void api.evaluate(graph, timeline, scene, time, controller.signal).then(
        (state) => { if (!controller.signal.aborted) setResponse({ key, state }); },
        (error: unknown) => {
          if (!controller.signal.aborted) setResponse({ key, error: error instanceof Error ? error.message : 'Could not evaluate this scene.' });
        },
      );
    }, 90);
    return () => { clearTimeout(timer); controller.abort(); };
  }, [graph, key, scene, time, timeline]);

  useEffect(() => {
    const target = canvas.current;
    const state = current?.state;
    if (!target || !state?.supported) return;
    const context = target.getContext('2d');
    if (!context) return;
    target.width = 854;
    target.height = Math.max(1, Math.round(854 * state.frameHeight / state.frameWidth));
    context.fillStyle = state.background;
    context.fillRect(0, 0, target.width, target.height);
    const scale = target.width / state.frameWidth;
    context.translate(target.width/2, target.height/2);
    context.scale(scale, -target.height / state.frameHeight);
    context.lineWidth = 3 / scale;
    for (const object of state.objects) {
      if (!object.visible) continue;
      context.fillStyle = object.color;
      context.strokeStyle = object.color;
      context.beginPath();
      for (const path of object.paths) {
        path.forEach(([x, y], index) => { if (index === 0) context.moveTo(x, y); else context.lineTo(x, y); });
        if (object.closed) context.closePath();
      }
      context.globalAlpha = object.fillOpacity;
      context.fill();
      context.globalAlpha = object.strokeOpacity;
      context.stroke();
    }
  }, [current]);

  const state = current?.state;
  useEffect(() => {
    if (open && !dialog.current?.open) dialog.current?.showModal();
  }, [open]);

  if (!current && !open) return <div className="preview-empty" role="status">Evaluating approximate state…</div>;
  if (current?.error && !open) return <div className="preview-empty" role="status"><strong>Preview unavailable</strong><span>{current.error}</span></div>;
  if (current && !state?.supported && !open) {
    const warnings = [...new Set(state?.warnings.map((warning) => warning.message))].slice(0, 3);
    return <div className="preview-empty" role="status"><strong>Manim preview required</strong>
      {warnings.map((warning) => <span key={warning}>{warning}</span>)}
      <span>Use Preview frame to render this scene.</span>
    </div>;
  }
  const affected = state?.objects.filter((object) => object.framePlacement === 'crossing' || object.framePlacement === 'outside') ?? [];
  const selected = state?.objects.find((object) => object.nodeId === selectedNodeId);
  const rows = selected && !affected.includes(selected) ? [selected, ...affected] : affected;
  return <>
    {state?.supported && <div className="approximate-preview" aria-label="Approximate scene preview">
      <canvas ref={canvas} aria-label={`Approximate geometry at ${state.time.toFixed(2)} seconds`} />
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
      {!current && <p role="status">Evaluating approximate state…</p>}
      {current && !state?.supported && <p role="status">{current.error ?? 'Use Preview frame for this scene.'}</p>}
      {state?.supported && <>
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
