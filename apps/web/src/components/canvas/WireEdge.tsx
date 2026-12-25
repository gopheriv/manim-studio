import { memo, type CSSProperties } from 'react';
import { getBezierPath, type EdgeProps } from '@xyflow/react';
import { useLivePart, useLiveText } from '../../live/LiveContext';
import { wireFlow } from '../../live/wires';
import { useStudio } from '../../store';

/** Dashes move with the time cursor, so they stand still when the video does and run back when it is scrubbed back. */
const PER_SECOND = 90;
const PER_UNIT = 60;

function WireEdge({ id, source, target, sourceX, sourceY, targetX, targetY, sourcePosition, targetPosition, selected, data }: EdgeProps) {
  const [path] = getBezierPath({ sourceX, sourceY, targetX, targetY, sourcePosition, targetPosition });
  const shift = useLiveText((time, live) => {
    if (!live) return '';
    if (live.isHeld) return live.heldWires.has(id) ? (-PER_UNIT * live.valueAt(source, time)).toFixed(1) : '';
    const direction = wireFlow(live.spans.get(id), time);
    return direction ? (-direction * PER_SECOND * time).toFixed(1) : '';
  });
  const touched = useStudio((state) => state.selectedNodeId === source || state.selectedNodeId === target);
  const tint = useLivePart((live) => live?.tints.get(target) ?? live?.tints.get(source));
  return <g className={`wire${shift ? ' live' : ''}${selected || touched ? ' on' : ''}${data?.follows ? ' follows' : ''}`} style={tint ? { '--tint': tint } as CSSProperties : undefined}>
    <path className="react-flow__edge-interaction" d={path} fill="none" strokeOpacity={0} strokeWidth={16} />
    <path className="w-line react-flow__edge-path" d={path} />
    {shift && <><path className="w-glow" d={path} /><path className="w-pulse" d={path} strokeDashoffset={shift} /></>}
  </g>;
}

export default memo(WireEdge);
