import { useEffect, useMemo, useRef, useState, type CSSProperties, type PointerEvent as ReactPointerEvent, type ReactNode } from 'react';
import { rulerMarks, type RulerMark, type StageScale } from '../../live/axes';
import { formatValue } from '../../live/expression';

const ticks = (marks: RulerMark[], vertical: boolean) => marks.map(({ at, label }) => {
  const p = (at * 1000).toFixed(1);
  const length = label === null && at > 0.02 && at < 0.98 ? 4 : 9;
  return vertical ? `M${10 - length} ${p}H10` : `M${p} 0V${length}`;
}).join('') || 'M0 0';

const percent = (value: number) => `${(value * 100).toFixed(3)}%`;

/** The picture with rulers along its left and bottom edges, in the units of the scene's axes when it has readable ones. */
export function StageRig({ frameWidth, frameHeight, scale, background, children }: {
  frameWidth: number;
  frameHeight: number;
  scale: StageScale;
  background: string;
  children: ReactNode;
}) {
  const frame = useRef<HTMLDivElement>(null);
  const [size, setSize] = useState({ width: 560, height: 315 });
  const [mouse, setMouse] = useState<[number, number] | null>(null);
  useEffect(() => {
    const element = frame.current;
    if (!element || typeof ResizeObserver === 'undefined') return;
    const observer = new ResizeObserver(([entry]) => {
      const { width, height } = entry.contentRect;
      if (width > 0 && height > 0) setSize((last) => last.width === width && last.height === height ? last : { width, height });
    });
    observer.observe(element);
    return () => observer.disconnect();
  }, []);
  const across = useMemo(() => rulerMarks(scale.fromX(-frameWidth / 2), scale.fromX(frameWidth / 2), size.width), [frameWidth, scale, size.width]);
  const down = useMemo(() => rulerMarks(scale.fromY(frameHeight / 2), scale.fromY(-frameHeight / 2), size.height), [frameHeight, scale, size.height]);

  const follow = (event: ReactPointerEvent<HTMLDivElement>) => {
    const box = event.currentTarget.getBoundingClientRect();
    if (!(box.width > 0) || !(box.height > 0)) return;
    const at: [number, number] = [(event.clientX - box.left) / box.width, (event.clientY - box.top) / box.height];
    setMouse(at.every((value) => value >= 0 && value <= 1) ? at : null);
  };
  return (
    <div className="rig" style={{ '--ratio': frameWidth / frameHeight } as CSSProperties}>
      <div className="ruler-y" aria-hidden="true">
        <svg viewBox="0 0 10 1000" preserveAspectRatio="none"><path d={ticks(down, true)} /></svg>
        {down.map((mark) => mark.label !== null && <span key={mark.label} style={{ top: percent(mark.at) }}>{mark.label}</span>)}
        {mouse && <i style={{ top: percent(mouse[1]) }} />}
      </div>
      <div ref={frame} className="frame" style={{ aspectRatio: `${frameWidth} / ${frameHeight}`, background }} onPointerMove={follow} onPointerLeave={() => setMouse(null)}>
        {children}
        {mouse && <span className="where" aria-hidden="true">
          {`x ${formatValue(scale.fromX((mouse[0] - 0.5) * frameWidth))}   y ${formatValue(scale.fromY((0.5 - mouse[1]) * frameHeight))}`}
        </span>}
      </div>
      <span className="corner" aria-hidden="true" />
      <div className="ruler-x" aria-hidden="true">
        <svg viewBox="0 0 1000 10" preserveAspectRatio="none"><path d={ticks(across, false)} /></svg>
        {across.map((mark) => mark.label !== null && <span key={mark.label} style={{ left: percent(mark.at) }}>{mark.label}</span>)}
        {mouse && <i style={{ left: percent(mouse[0]) }} />}
      </div>
    </div>
  );
}
