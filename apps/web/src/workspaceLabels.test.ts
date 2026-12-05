import { describe, expect, it } from 'vitest';
import { projectSavedMessage, workspaceLabel } from './workspaceLabels';

describe('workspace labels', () => {
  it('names a local workspace and a signed-in hosted account', () => {
    expect(workspaceLabel({ hosted: false, username: null })).toBe('LOCAL WORKSPACE');
    expect(workspaceLabel({ hosted: true, username: 'ada' })).toBe('HOSTED WORKSPACE · ada');
    expect(workspaceLabel({ hosted: true, username: null })).toBe('HOSTED WORKSPACE');
  });

  it('says where a saved project lives', () => {
    expect(projectSavedMessage({ hosted: false, username: null }, 0)).toBe('Project saved locally.');
    expect(projectSavedMessage({ hosted: true, username: 'ada' }, 0)).toBe('Project saved to your account.');
    expect(projectSavedMessage({ hosted: true, username: 'ada' }, 1)).toBe('Project saved with 1 imported asset.');
    expect(projectSavedMessage({ hosted: false, username: null }, 3)).toBe('Project saved with 3 imported assets.');
  });
});
