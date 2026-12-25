import { browserAccountId } from './api';
import type { SceneRevisionIdentity } from './sceneRevision';

function storageKey(identity: SceneRevisionIdentity): string {
  const account = browserAccountId();
  const identityParts = account ? [account, identity.projectId, identity.sceneId] : [identity.projectId, identity.sceneId];
  return `manim-studio.proposal-run.v1:${JSON.stringify(identityParts)}`;
}

export function readProposalRun(identity: SceneRevisionIdentity, currentRevision?: () => string): string | null {
  try {
    const value = JSON.parse(sessionStorage.getItem(storageKey(identity)) ?? 'null');
    if (!value || typeof value.id !== 'string' || !/^[0-9a-f-]{36}$/.test(value.id)) return null;
    return value.revision === (currentRevision ? currentRevision() : identity.revision) ? value.id : null;
  } catch {
    return null;
  }
}

export function rememberProposalRun(identity: SceneRevisionIdentity, id: string): void {
  try {
    sessionStorage.setItem(storageKey(identity), JSON.stringify({ id, revision: identity.revision }));
  } catch {
    // Review remains available in this page when browser storage is disabled.
  }
}

export function forgetProposalRun(identity: SceneRevisionIdentity, id: string): void {
  try {
    const key = storageKey(identity);
    const value = JSON.parse(sessionStorage.getItem(key) ?? 'null');
    if (value?.id === id) sessionStorage.removeItem(key);
  } catch {
    // The server retains the authoritative decision.
  }
}
