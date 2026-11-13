import { describe, expect, it } from 'vitest';
import type { VisualFinding, VisualRepairSource, VisualReport } from './types';
import { visualRepairResult } from './visualRepair';

const overlap: VisualFinding = {
  code: 'visual.label_overlap', time: .5, nodeId: 'left', relatedNodeId: 'right',
  evidence: 'native_bounds', message: 'Labels overlap.', resolution: 'Separate the labels.',
};
const source: VisualRepairSource = {
  jobId: 'original', candidateIrDigest: 'candidate', changedNodeId: 'left', finding: overlap, baselineFindings: [overlap],
  strategy: 'label', baselineSamples: [],
};
const sample = { time: .5, requestedTime: .5, reasons: [], foregroundFraction: .1, edges: [], nativeLabelIds: ['left', 'right'] };
const report: VisualReport = {
  schemaVersion: 'm2m.visual.v1', status: 'complete', irDigest: 'candidate', samples: [sample], findings: [], checks: [], omittedFindings: 0,
};

describe('visual repair verification', () => {
  it('requires a matching candidate and sampled evidence for both labels', () => {
    expect(visualRepairResult(source, report).verified).toBe(true);
    expect(visualRepairResult(source, { ...report, irDigest: 'other' }).verified).toBe(false);
    expect(visualRepairResult(source, { ...report, samples: [{ ...sample, time: .6 }] }).verified).toBe(false);
    expect(visualRepairResult(source, { ...report, samples: [{ ...sample, nativeLabelIds: ['left'] }] }).verified).toBe(false);
    expect(visualRepairResult(source, { ...report, omittedFindings: 1 }).verified).toBe(false);
  });

  it('blocks a recurrent overlap or a new finding involving the moved label', () => {
    const recurrent = { ...overlap, nodeId: 'right', relatedNodeId: 'left' };
    expect(visualRepairResult(source, { ...report, findings: [recurrent] }).message).toContain('still appears');
    const regression = { ...overlap, nodeId: 'other', relatedNodeId: 'left' };
    expect(visualRepairResult(source, { ...report, findings: [regression] }).message).toContain('new finding');
    const shift = { ...overlap, code: 'visual.layout_shift', evidence: 'native_layout', relatedNodeId: null } as const;
    expect(visualRepairResult(source, { ...report, findings: [shift] }).verified).toBe(false);
  });

  it('requires the contrast check to have run on the same label', () => {
    const finding = { ...overlap, code: 'visual.label_low_contrast', relatedNodeId: null } as const;
    const repair = { ...source, finding, baselineFindings: [finding] };
    expect(visualRepairResult(repair, report).verified).toBe(false);
    expect(visualRepairResult(repair, { ...report, samples: [{ ...sample, labelContrastIds: ['left'] }] }).verified).toBe(true);
  });

  it('checks viewport containment, prior evidence, and regressions across the scene', () => {
    const framing = { ...overlap, code: 'visual.object_framing', evidence: 'native_layout', nodeId: 'dot', relatedNodeId: null } as const;
    const baseline = { ...sample, measuredObjectIds: ['dot', 'right'], framedObjectIds: ['right'] };
    const repair: VisualRepairSource = { ...source, strategy: 'viewport', changedNodeId: null,
      finding: framing, baselineFindings: [framing], baselineSamples: [baseline] };
    const candidate = { ...report, samples: [{ ...baseline, framedObjectIds: ['dot', 'right'] }] };
    expect(visualRepairResult(repair, candidate).verified).toBe(true);
    expect(visualRepairResult(repair, { ...report, samples: [baseline] }).verified).toBe(false);
    expect(visualRepairResult(repair, { ...report, samples: [{ ...candidate.samples[0], nativeLabelIds: [] }] }).verified).toBe(false);
    const regression = { ...overlap, code: 'visual.label_small', nodeId: 'other', relatedNodeId: null } as const;
    expect(visualRepairResult(repair, { ...candidate, findings: [regression] }).message).toContain('wider frame has a new finding');
  });
});
