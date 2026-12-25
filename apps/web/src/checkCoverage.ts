import type { TwinReport, VisualReport } from './types';

/** What the checks of a scene reached. A result is only worth as much as this. */
export type CheckCoverage = {
  /** The moments of the video that were looked at, in order. */
  times: number[];
  /** Objects whose place neither the layout check nor a sampled frame gives. */
  unknown: string[];
  /** Every object that is drawn. */
  objects: number;
};

/**
 * Puts together what the layout check could not size and what the sampled frames measured.
 * `objectIds` are the blocks that draw something: the layout check also lists motion paths it cannot follow.
 */
export function checkCoverage(twin: TwinReport | null | undefined, report: VisualReport | null | undefined, objectIds: ReadonlySet<string>): CheckCoverage {
  const unsized = new Set((twin?.gaps ?? []).map((gap) => gap.nodeId).filter((id) => objectIds.has(id)));
  const measured = new Set((report?.samples ?? []).flatMap((sample) => [...sample.measuredObjectIds ?? [], ...sample.nativeLabelIds ?? []]));
  return {
    times: [...new Set((report?.samples ?? []).map((sample) => sample.time))].sort((left, right) => left - right),
    unknown: [...unsized].filter((id) => !measured.has(id)),
    objects: (twin?.estimatedNodes ?? 0) + unsized.size,
  };
}

export const timesText = (times: readonly number[]) => times.map((time) => `${time.toFixed(2)} s`).join(', ');

/** The result in words. It speaks of the frames that were looked at, never of the whole video. */
export function checkSummary(status: VisualReport['status'], { unknown }: Pick<CheckCoverage, 'unknown'>): string {
  if (status === 'not_run') return 'Visual checks did not run.';
  if (status === 'findings') return 'Visual checks found issues.';
  return status === 'partial' || unknown.length
    ? 'No issues in what could be checked. Part of the scene was not checked.'
    : 'No issues in the frames that were checked.';
}
