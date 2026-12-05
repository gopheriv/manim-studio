export type MinimapSize = { width: number; height: number };

const FULL_MINIMAP: MinimapSize = { width: 200, height: 150 };
const COMPACT_MINIMAP: MinimapSize = { width: 120, height: 80 };

/**
 * The minimap for a canvas of this size in pixels: full size in a roomy canvas, compact in a smaller one, and none in a
 * small window, where even the compact one would cover a large share of the graph.
 */
export function minimapSize(canvasWidth: number, canvasHeight: number): MinimapSize | null {
  if (canvasWidth < 440 || canvasHeight < 240) return null;
  if (canvasWidth < 760 || canvasHeight < 400) return COMPACT_MINIMAP;
  return FULL_MINIMAP;
}

/** Fit view keeps blocks clear of the minimap (bottom right, 15 px from the edges) and the zoom controls (bottom left). */
export function fitViewOptions(minimap: MinimapSize | null) {
  return { padding: { top: '32px', left: '64px', bottom: '32px', right: `${(minimap?.width ?? 0) + 32}px` } } as const;
}
