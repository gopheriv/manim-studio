import { describe, expect, it } from 'vitest';
import { isPipelineActive, PIPELINE_STAGES } from './pipelineStatus';

describe('pipelineStatus', () => {
  it('treats queued, proposing, and all 6 pipeline stages as active', () => {
    for (const status of ['created', 'retrieving', 'proposing', 'validating', 'repairing']) {
      expect(isPipelineActive(status), status).toBe(true);
    }
    expect(PIPELINE_STAGES).toHaveLength(6);
    for (const stage of PIPELINE_STAGES) {
      expect(isPipelineActive(stage.id), stage.id).toBe(true);
    }
  });

  it('treats terminal and review states as inactive', () => {
    for (const status of ['ready_for_review', 'applied', 'committed', 'failed', 'cancelled', 'superseded', 'budget_exhausted']) {
      expect(isPipelineActive(status), status).toBe(false);
    }
  });
});
