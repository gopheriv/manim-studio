export type PlacementRect = {
  left: number;
  top: number;
  right: number;
  bottom: number;
};

const NODE_WIDTH = 150;
const NODE_HEIGHT = 110;
const CANVAS_INSET = 16;
const NODE_GAP = 16;

function overlapArea(a: PlacementRect, b: PlacementRect | null): number {
  if (!b) return 0;
  const width = Math.max(0, Math.min(a.right, b.right) - Math.max(a.left, b.left));
  const height = Math.max(0, Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top));
  return width * height;
}

/** Choose a visible, mostly unoccupied screen point for a newly clicked library block. */
export function chooseNodeScreenPosition(
  canvas: PlacementRect,
  occupied: PlacementRect[],
  minimap: PlacementRect | null,
): { x: number; y: number } {
  const canvasWidth = Math.max(1, canvas.right - canvas.left);
  const canvasHeight = Math.max(1, canvas.bottom - canvas.top);
  const insetX = Math.min(CANVAS_INSET, Math.max(0, (canvasWidth - 1) / 2));
  const insetY = Math.min(CANVAS_INSET, Math.max(0, (canvasHeight - 1) / 2));
  const width = Math.min(NODE_WIDTH, Math.max(1, canvasWidth - insetX * 2));
  const height = Math.min(NODE_HEIGHT, Math.max(1, canvasHeight - insetY * 2));
  const maxX = canvas.right - insetX - width;
  const maxY = canvas.bottom - insetY - height;
  const stepX = width + NODE_GAP;
  const stepY = height + NODE_GAP;
  let fallback = { x: canvas.left + insetX, y: canvas.top + insetY };
  let leastMinimapOverlap = Number.POSITIVE_INFINITY;
  let leastNodeOverlap = Number.POSITIVE_INFINITY;

  for (let y = canvas.top + insetY; y <= maxY; y += stepY) {
    for (let x = canvas.left + insetX; x <= maxX; x += stepX) {
      const candidate = { left: x, top: y, right: x + width, bottom: y + height };
      const minimapOverlap = overlapArea(candidate, minimap);
      const nodeOverlap = occupied.reduce((sum, rect) => sum + overlapArea(candidate, rect), 0);
      if (minimapOverlap < leastMinimapOverlap
        || (minimapOverlap === leastMinimapOverlap && nodeOverlap < leastNodeOverlap)) {
        leastMinimapOverlap = minimapOverlap;
        leastNodeOverlap = nodeOverlap;
        fallback = { x, y };
      }
      if (minimapOverlap === 0 && nodeOverlap === 0) return { x, y };
    }
  }

  return fallback;
}
