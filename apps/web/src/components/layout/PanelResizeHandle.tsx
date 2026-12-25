import { useRef, type KeyboardEvent as ReactKeyboardEvent, type CSSProperties, type PointerEvent } from 'react';
import type { PanelSide } from '../../panelLayout';

export function PanelResizeHandle({ side, value, style, onResize }: { side: PanelSide; value: number; style?: CSSProperties; onResize: (side: PanelSide, value: number) => void }) {
  const drag = useRef<{ pointerId: number; startX: number; startValue: number } | null>(null);
  const label = side === 'library' ? 'Resize side panel' : 'Resize properties';

  const onPointerDown = (event: PointerEvent<HTMLDivElement>) => {
    event.preventDefault();
    event.currentTarget.setPointerCapture(event.pointerId);
    drag.current = { pointerId: event.pointerId, startX: event.clientX, startValue: value };
  };
  const onPointerMove = (event: PointerEvent<HTMLDivElement>) => {
    const current = drag.current;
    if (!current || current.pointerId !== event.pointerId) return;
    const direction = side === 'library' ? 1 : -1;
    onResize(side, current.startValue + (event.clientX - current.startX) * direction);
  };
  const onPointerEnd = (event: PointerEvent<HTMLDivElement>) => {
    if (drag.current?.pointerId === event.pointerId) drag.current = null;
  };
  const onKeyDown = (event: ReactKeyboardEvent<HTMLDivElement>) => {
    if (event.key !== 'ArrowLeft' && event.key !== 'ArrowRight') return;
    event.preventDefault();
    const amount = (event.shiftKey ? 24 : 8) * (event.key === 'ArrowRight' ? 1 : -1);
    const direction = side === 'library' ? 1 : -1;
    onResize(side, value + amount * direction);
  };

  return <div className="split" style={style} role="separator" aria-label={label} aria-orientation="vertical"
    aria-valuemin={side === 'library' ? 180 : 240} aria-valuemax={side === 'library' ? 300 : 360}
    aria-valuenow={value} aria-valuetext={`${value} pixels`} tabIndex={0}
    onPointerDown={onPointerDown} onPointerMove={onPointerMove} onPointerUp={onPointerEnd} onPointerCancel={onPointerEnd} onKeyDown={onKeyDown} />;
}
