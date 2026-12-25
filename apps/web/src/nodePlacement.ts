export type PlacementRect = {
  left: number;
  top: number;
  right: number;
  bottom: number;
};

// The widest block, and the room it needs so that a wire can be drawn between two of them.
const NODE_WIDTH = 172;
const NODE_HEIGHT = 54;
const GAP = { x: 44, y: 16 };
const CANVAS_INSET = 16;
const STEP = 12;

function overlapArea(a: PlacementRect, b: PlacementRect): number {
  const width = Math.max(0, Math.min(a.right, b.right) - Math.max(a.left, b.left));
  const height = Math.max(0, Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top));
  return width * height;
}

/** Choose a visible, mostly unoccupied screen point for a newly clicked library block. */
export function chooseNodeScreenPosition(
  canvas: PlacementRect,
  occupied: PlacementRect[],
  /** What lies over the canvas: the minimap and the tools in its corners. */
  overlays: readonly PlacementRect[],
  zoom = 1,
): { x: number; y: number } {
  const canvasWidth = Math.max(1, canvas.right - canvas.left);
  const canvasHeight = Math.max(1, canvas.bottom - canvas.top);
  const insetX = Math.min(CANVAS_INSET, Math.max(0, (canvasWidth - 1) / 2));
  const insetY = Math.min(CANVAS_INSET, Math.max(0, (canvasHeight - 1) / 2));
  const width = Math.min(NODE_WIDTH * zoom, Math.max(1, canvasWidth - insetX * 2));
  const height = Math.min(NODE_HEIGHT * zoom, Math.max(1, canvasHeight - insetY * 2));
  const maxX = canvas.right - insetX - width;
  const maxY = canvas.bottom - insetY - height;
  let fallback = { x: canvas.left + insetX, y: canvas.top + insetY };
  let leastCovered = Number.POSITIVE_INFINITY;
  let leastNodeOverlap = Number.POSITIVE_INFINITY;

  for (let y = canvas.top + insetY; y <= maxY; y += STEP) {
    for (let x = canvas.left + insetX; x <= maxX; x += STEP) {
      const candidate = { left: x, top: y, right: x + width, bottom: y + height };
      const covered = overlays.reduce((sum, rect) => sum + overlapArea(candidate, rect), 0);
      const roomy = { left: x - GAP.x * zoom, top: y - GAP.y * zoom, right: candidate.right + GAP.x * zoom, bottom: candidate.bottom + GAP.y * zoom };
      const nodeOverlap = occupied.reduce((sum, rect) => sum + overlapArea(roomy, rect), 0);
      if (covered < leastCovered
        || (covered === leastCovered && nodeOverlap < leastNodeOverlap)) {
        leastCovered = covered;
        leastNodeOverlap = nodeOverlap;
        fallback = { x, y };
      }
      if (covered === 0 && nodeOverlap === 0) return { x, y };
    }
  }

  return fallback;
}
