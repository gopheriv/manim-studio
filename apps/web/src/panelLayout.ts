export type PanelSide = 'library' | 'inspector';
export type PanelSizes = { library: number; inspector: number };

export const DEFAULT_PANEL_SIZES: PanelSizes = { library: 235, inspector: 314 };
const PANEL_SIZE_BOUNDS: Record<PanelSide, { min: number; max: number }> = {
  library: { min: 180, max: 300 },
  inspector: { min: 240, max: 360 },
};

export function clampPanelSize(side: PanelSide, value: number): number {
  const bounds = PANEL_SIZE_BOUNDS[side];
  return Math.round(Math.min(bounds.max, Math.max(bounds.min, value)));
}

export function setPanelSize(sizes: PanelSizes, side: PanelSide, value: number): PanelSizes {
  return { ...sizes, [side]: clampPanelSize(side, value) };
}

export function resizePanel(sizes: PanelSizes, side: PanelSide, pointerDelta: number): PanelSizes {
  const direction = side === 'library' ? 1 : -1;
  return setPanelSize(sizes, side, sizes[side] + pointerDelta * direction);
}

export function parsePanelSizes(value: string | null): PanelSizes {
  if (!value) return DEFAULT_PANEL_SIZES;
  try {
    const saved = JSON.parse(value) as Partial<PanelSizes>;
    return {
      library: clampPanelSize('library', Number(saved.library) || DEFAULT_PANEL_SIZES.library),
      inspector: clampPanelSize('inspector', Number(saved.inspector) || DEFAULT_PANEL_SIZES.inspector),
    };
  } catch {
    return DEFAULT_PANEL_SIZES;
  }
}
