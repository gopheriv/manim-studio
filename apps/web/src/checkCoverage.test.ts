import { describe, expect, it } from 'vitest';
import { checkCoverage, checkSummary, timesText } from './checkCoverage';
import type { TwinReport, VisualReport } from './types';

const sample = (time: number, measured: string[] = [], labels: string[] = []): VisualReport['samples'][number] =>
  ({ requestedTime: time, time, reasons: [], foregroundFraction: 0.1, edges: [], measuredObjectIds: measured, nativeLabelIds: labels });
const report = (samples: VisualReport['samples'], status: VisualReport['status'] = 'complete'): VisualReport =>
  ({ schemaVersion: 'm2m.visual.v1', status, samples, findings: [], checks: [], omittedFindings: 0 });
const twin = (estimatedNodes: number, gaps: string[]): TwinReport =>
  ({ version: 'm2m.twin.v1', passed: true, duration: 2, frameWidth: 14, frameHeight: 8, samples: 9, quantum: 0.25, estimatedNodes, findings: [], gaps: gaps.map((nodeId) => ({ nodeId, reason: '' })) });

describe('what the checks of a candidate reached', () => {
  const objects = new Set(['circle', 'arc', 'label', 'surface']);

  it('counts only objects that neither the layout check nor a sampled frame places', () => {
    // The motion path is an animation, and the label and arc were measured in the video.
    const found = checkCoverage(twin(1, ['arc', 'label', 'surface', 'path', 'surface']), report([sample(1.5, ['arc']), sample(0.25, [], ['label']), sample(1.5)]), objects);
    expect(found).toEqual({ times: [0.25, 1.5], unknown: ['surface'], objects: 4 });
    expect(timesText(found.times)).toBe('0.25 s, 1.50 s');
  });

  it('says nothing about objects before the layout check has answered', () => {
    expect(checkCoverage(undefined, report([sample(0)]), objects)).toEqual({ times: [0], unknown: [], objects: 0 });
    expect(checkCoverage(twin(2, []), null, objects)).toEqual({ times: [], unknown: [], objects: 2 });
  });

  it('never calls a partly checked scene free of issues', () => {
    const all = { unknown: [] };
    expect(checkSummary('complete', all)).toBe('No issues in the frames that were checked.');
    for (const partly of [checkSummary('complete', { unknown: ['surface'] }), checkSummary('partial', all)]) expect(partly).toContain('Part of the scene was not checked');
    expect(checkSummary('findings', all)).toBe('Visual checks found issues.');
    expect(checkSummary('not_run', all)).toBe('Visual checks did not run.');
  });
});
