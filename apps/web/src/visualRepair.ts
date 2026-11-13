import type { VisualFinding, VisualRepairSource, VisualReport } from './types';

function sameFinding(first: VisualFinding, second: VisualFinding) {
  if (first.code !== second.code) return false;
  return (first.nodeId === second.nodeId && first.relatedNodeId === second.relatedNodeId)
    || (first.code === 'visual.label_overlap' && first.nodeId === second.relatedNodeId && first.relatedNodeId === second.nodeId);
}

function sampleAt(report: VisualReport, time: number) {
  return report.samples.find((item) => Math.abs(item.time - time) < 1e-6);
}

function viewportCoverage(source: VisualRepairSource, report: VisualReport) {
  const target = source.finding.nodeId;
  if (!target || !sampleAt(report, source.finding.time)?.framedObjectIds?.includes(target)) return false;
  const keys = ['measuredObjectIds', 'framedObjectIds', 'nativeLabelIds', 'labelSizeIds', 'labelContrastIds'] as const;
  return source.baselineSamples.length > 0 && source.baselineSamples.every((before) => {
    const after = sampleAt(report, before.time);
    if (!after || keys.some((key) => before[key]?.some((id) => !after[key]?.includes(id)))) return false;
    return !before.measuredObjectIds?.includes(target) || Boolean(after.framedObjectIds?.includes(target));
  });
}

export function visualRepairResult(source: VisualRepairSource, report: VisualReport | null | undefined) {
  const inconclusive = { verified: false, message: 'The candidate could not be checked against the original sampled frame.' };
  if (!report || report.irDigest !== source.candidateIrDigest || report.omittedFindings) return inconclusive;

  const { finding } = source;
  const viewport = source.strategy === 'viewport';
  const ids = [finding.nodeId, finding.relatedNodeId].filter((id): id is string => Boolean(id));
  if (report.findings.some((item) => sameFinding(item, finding) || (viewport && item.nodeId === finding.nodeId
      && ['visual.offscreen', 'visual.possible_clipping'].includes(item.code)))) {
    return { verified: false, message: 'The original finding still appears in the candidate samples.' };
  }
  const sample = sampleAt(report, finding.time);
  const checked = finding.code === 'visual.label_small' ? sample?.labelSizeIds
    : finding.code === 'visual.label_low_contrast' ? sample?.labelContrastIds : sample?.nativeLabelIds;
  if (viewport ? !viewportCoverage(source, report) : !checked || !ids.length || ids.some((id) => !checked.includes(id))) return inconclusive;

  const regressions = report.findings.filter((item) => (viewport || (
    ['native_bounds', 'pixels_and_native_label', 'native_layout', 'native_layout_and_estimate'].includes(item.evidence)
    && [item.nodeId, item.relatedNodeId].includes(source.changedNodeId)))
    && !source.baselineFindings.some((baseline) => sameFinding(item, baseline)));
  if (regressions.length) {
    return { verified: false, message: `${viewport ? 'The wider frame' : 'The edited block'} has a new finding. ${regressions[0].message}` };
  }
  return { verified: true, message: 'The original finding did not recur in the candidate samples.' };
}
