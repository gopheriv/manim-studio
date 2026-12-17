import { describe, expect, it } from 'vitest';
import { queryKeys } from './queries';

describe('queryKeys', () => {
  it('produces stable, scoped cache keys for entity queries', () => {
    expect(queryKeys.session).toEqual(['session']);
    expect(queryKeys.projects).toEqual(['projects']);
    expect(queryKeys.render('job-1')).toEqual(['render', 'job-1']);
    expect(queryKeys.renderHistory('proj-1')).toEqual(['render-history', 'proj-1']);
    expect(queryKeys.projectAssets('proj-1')).toEqual(['project-assets', 'proj-1']);
    expect(queryKeys.sceneRevisions('proj-1', 'scene-2', '2026-01-01')).toEqual(['scene-revisions', 'proj-1', 'scene-2', '2026-01-01']);
    expect(queryKeys.visionReview('job-1')).toEqual(['vision-review', 'job-1']);
    expect(queryKeys.proposalRun('run-1')).toEqual(['proposal-run', 'run-1']);
  });
});
