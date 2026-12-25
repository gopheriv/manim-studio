export const DOCK_TABS = ['Timeline', 'Code', 'Logs', 'Audio', 'History', 'Assets'] as const;
export type DockTab = typeof DOCK_TABS[number];
export type BusyAction = 'save' | 'compile' | 'render' | null;
export type WorkspaceMessage = { kind: 'error' | 'success'; text: string; action?: { label: string; run: () => void } };
