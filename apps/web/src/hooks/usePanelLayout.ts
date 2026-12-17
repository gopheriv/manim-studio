import { useCallback, useEffect, useState } from 'react';
import { DEFAULT_PANEL_SIZES, parsePanelSizes, setPanelSize, type PanelSide, type PanelSizes } from '../panelLayout';

const PANEL_SIZES_KEY = 'manim-studio.panel-sizes';

export function usePanelLayout() {
  const [panelSizes, setPanelSizes] = useState<PanelSizes>(() => {
    try {
      return parsePanelSizes(localStorage.getItem(PANEL_SIZES_KEY));
    } catch {
      return DEFAULT_PANEL_SIZES;
    }
  });

  const resizePanelTo = useCallback((side: PanelSide, value: number) => {
    setPanelSizes((current) => setPanelSize(current, side, value));
  }, []);

  useEffect(() => {
    try {
      localStorage.setItem(PANEL_SIZES_KEY, JSON.stringify(panelSizes));
    } catch {
      // Panel resizing remains available when browser storage is disabled.
    }
  }, [panelSizes]);

  return { panelSizes, resizePanelTo };
}
