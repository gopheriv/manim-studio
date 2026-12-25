import type { Chapter, TimelineEvent } from './types';

/** Muted tints, so a chapter never competes with the colours of the objects inside it. */
export const CHAPTER_COLORS = ['#7ea6cf', '#c9a06a', '#7fb8a4', '#b394c9', '#c98f8f', '#9db07a'] as const;

const SAME_TIME = 1e-6;

export function nextChapterColor(chapters: readonly Chapter[]): string {
  const used = new Set(chapters.map((chapter) => chapter.color.toLowerCase()));
  return CHAPTER_COLORS.find((color) => !used.has(color)) ?? CHAPTER_COLORS[chapters.length % CHAPTER_COLORS.length];
}

export function chapterByNode(chapters: readonly Chapter[]): Map<string, Chapter> {
  const owners = new Map<string, Chapter>();
  for (const chapter of chapters) for (const id of chapter.nodeIds) if (!owners.has(id)) owners.set(id, chapter);
  return owners;
}

/** A chapter with only these blocks. A reusable block no longer shows what belonged to the others. */
function withBlocks(chapter: Chapter, nodeIds: string[]): Chapter {
  if (!chapter.macro) return { ...chapter, nodeIds };
  const left = new Set(nodeIds);
  const own = <T extends { nodeId: string }>(items: T[]) => items.filter((item) => left.has(item.nodeId));
  return { ...chapter, nodeIds, macro: { ...chapter.macro, parameters: own(chapter.macro.parameters), inputs: own(chapter.macro.inputs), outputs: own(chapter.macro.outputs) } };
}

/** Forgets blocks that are gone, repeated blocks and chapters left empty. Returns the same array when nothing changed. */
export function pruneChapters(chapters: Chapter[], nodeIds: ReadonlySet<string>): Chapter[] {
  const seen = new Set<string>();
  let changed = false;
  const next: Chapter[] = [];
  for (const chapter of chapters) {
    const kept = chapter.nodeIds.filter((id) => {
      if (!nodeIds.has(id) || seen.has(id)) return false;
      seen.add(id);
      return true;
    });
    if (kept.length !== chapter.nodeIds.length) changed = true;
    if (!kept.length) { changed = true; continue; }
    next.push(kept.length === chapter.nodeIds.length ? chapter : withBlocks(chapter, kept));
  }
  return changed ? next : chapters;
}

/** Moves blocks into a chapter, or out of every chapter when `chapterId` is null. A block belongs to one chapter at most. */
export function moveToChapter(chapters: Chapter[], nodeIds: readonly string[], chapterId: string | null): Chapter[] {
  const moving = new Set(nodeIds);
  if (!moving.size) return chapters;
  let changed = false;
  const next = chapters.map((chapter) => {
    if (chapter.id === chapterId) {
      const added = [...moving].filter((id) => !chapter.nodeIds.includes(id));
      if (!added.length) return chapter;
      changed = true;
      return { ...chapter, nodeIds: [...chapter.nodeIds, ...added] };
    }
    const kept = chapter.nodeIds.filter((id) => !moving.has(id));
    if (kept.length === chapter.nodeIds.length) return chapter;
    changed = true;
    return withBlocks(chapter, kept);
  }).filter((chapter) => chapter.nodeIds.length > 0);
  return changed ? next : chapters;
}

export function createChapter(chapters: Chapter[], nodeIds: readonly string[], id: string, name?: string): Chapter[] {
  const members = [...new Set(nodeIds)];
  if (!members.length) return chapters;
  const rest = moveToChapter(chapters, members, null);
  return [...rest, { id, name: name?.trim() || `Chapter ${chapters.length + 1}`, color: nextChapterColor(rest), nodeIds: members }];
}

/** When a chapter's own animations run, or null when none of its blocks are on the timeline. */
export function chapterTime(chapter: Chapter, timeline: readonly TimelineEvent[]): [number, number] | null {
  const own = new Set(chapter.nodeIds);
  let start = Infinity;
  let end = -Infinity;
  for (const event of timeline) {
    if (!own.has(event.nodeId)) continue;
    start = Math.min(start, event.start);
    end = Math.max(end, event.start + event.duration);
  }
  return Number.isFinite(start) ? [start, end] : null;
}

export type RibbonPart = { chapter: Chapter; number: number; start: number; end: number };

/** Chapters as one row over time: each lasts until the next one starts. */
export function chapterRibbon(chapters: readonly Chapter[], timeline: readonly TimelineEvent[]): RibbonPart[] {
  const timed = chapters
    .map((chapter, index) => ({ chapter, number: index + 1, time: chapterTime(chapter, timeline) }))
    .filter((part): part is typeof part & { time: [number, number] } => part.time !== null)
    .sort((left, right) => left.time[0] - right.time[0] || left.number - right.number);
  return timed.map(({ chapter, number, time }, index) => {
    const following = timed.slice(index + 1).find((part) => part.time[0] > time[0] + SAME_TIME);
    return { chapter, number, start: time[0], end: following ? following.time[0] : time[1] };
  });
}

export type Box = { x: number; y: number; width: number; height: number };
const PAD = 12;
const HEAD = 30;

/** The frame drawn around a chapter's blocks, with room for its title. */
export function chapterFrame(boxes: readonly Box[]): Box | null {
  if (!boxes.length) return null;
  const left = Math.min(...boxes.map((box) => box.x)) - PAD;
  const top = Math.min(...boxes.map((box) => box.y)) - HEAD;
  const right = Math.max(...boxes.map((box) => box.x + box.width)) + PAD;
  const bottom = Math.max(...boxes.map((box) => box.y + box.height)) + PAD;
  return { x: left, y: top, width: right - left, height: bottom - top };
}

export function contains(box: Box, x: number, y: number, margin = 0): boolean {
  return x >= box.x - margin && x <= box.x + box.width + margin && y >= box.y - margin && y <= box.y + box.height + margin;
}
