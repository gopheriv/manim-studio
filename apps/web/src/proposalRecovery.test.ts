import { afterEach, describe, expect, it, vi } from 'vitest';
import { readProposalRun, rememberProposalRun } from './proposalRecovery';
import { setBrowserSession } from './api';

describe('lazy proposal recovery validation', () => {
  afterEach(() => { setBrowserSession(null); vi.unstubAllGlobals(); });

  it('checks the full legacy digest only for an existing scoped record and never accepts mismatched content', () => {
    const entries = new Map<string, string>();
    vi.stubGlobal('sessionStorage', {
      getItem: (k: string) => entries.get(k) ?? null,
      setItem: (k: string, v: string) => entries.set(k, v),
    });
    const content = { projectId: 'p', sceneId: 's', revision: 'current-content' };
    const legacy = { ...content, revision: 'persisted-layout' };
    const compute = vi.fn(() => legacy.revision);
    const id = '12345678-abcd-1234-abcd-123456789abc';
    expect(readProposalRun(content, compute)).toBeNull();
    expect(compute).not.toHaveBeenCalled();
    rememberProposalRun(legacy, id);
    expect(readProposalRun(content, compute)).toBe(id);
    expect(compute).toHaveBeenCalledTimes(1);
    expect(readProposalRun(content, () => 'changed')).toBeNull();
    setBrowserSession({ hosted: true, csrfToken: null, account: { id: 'other', username: 'other' } });
    expect(readProposalRun(content, compute)).toBeNull();
    expect(compute).toHaveBeenCalledTimes(1);
  });
});
