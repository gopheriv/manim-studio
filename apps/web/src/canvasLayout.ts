export type MinimapSize = { width: number; height: number };

const MINIMAP: MinimapSize = { width: 200, height: 150 };

/**
 * The minimap for a canvas of this size in pixels, or none: in a small window it would cover a large share of the
 * graph (a third of the canvas at 800 × 510), so it is hidden there.
 */
export function minimapSize(canvasWidth: number, canvasHeight: number): MinimapSize | null {
  return canvasWidth < 560 || canvasHeight < 260 ? null : MINIMAP;
}

/** Fit view keeps blocks clear of the minimap (bottom right, 15 px from the edges) and the zoom controls (bottom left). */
export function fitViewOptions(minimap: MinimapSize | null) {
  return { padding: { top: '32px', left: '64px', bottom: '32px', right: `${(minimap?.width ?? 0) + 32}px` } } as const;
}
