export const DOCK_TABS = ['Timeline', 'Audio', 'History', 'Assets', 'Code', 'AI Search', 'Logs'] as const;
export type DockTab = typeof DOCK_TABS[number];
export type BusyAction = 'save' | 'compile' | 'render' | null;
export type WorkspaceMessage = { kind: 'error' | 'success'; text: string };
