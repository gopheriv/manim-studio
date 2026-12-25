/** Where the editor keeps projects: the API on this computer, or a signed-in account on a hosted server. */
export type WorkspaceOwner = { hosted: boolean; username: string | null };

/** The footer label that says whose workspace is open. */
export function workspaceLabel(owner: WorkspaceOwner): string {
  if (!owner.hosted) return 'Local workspace';
  return owner.username ? `Hosted workspace · ${owner.username}` : 'Hosted workspace';
}

/** The confirmation after a save, naming where the project now lives. */
export function projectSavedMessage(owner: WorkspaceOwner, importedAssetCount: number): string {
  if (importedAssetCount) return `Project saved with ${importedAssetCount} imported asset${importedAssetCount === 1 ? '' : 's'}.`;
  return owner.hosted ? 'Project saved to your account.' : 'Project saved locally.';
}
