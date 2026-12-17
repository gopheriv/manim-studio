import type { AudioClip } from '../types';

function formatTimestamp(seconds: number, decimalSeparator: ',' | '.'): string {
  const clamped = Math.max(0, Number.isFinite(seconds) ? seconds : 0);
  const totalMs = Math.round(clamped * 1000);
  const hours = Math.floor(totalMs / 3_600_000);
  const minutes = Math.floor((totalMs % 3_600_000) / 60_000);
  const secs = Math.floor((totalMs % 60_000) / 1000);
  const millis = totalMs % 1000;
  return `${String(hours).padStart(2, '0')}:${String(minutes).padStart(2, '0')}:${String(secs).padStart(2, '0')}${decimalSeparator}${String(millis).padStart(3, '0')}`;
}

function wrapCaption(text: string, maxChars = 42): string {
  const words = text.trim().replace(/\s+/g, ' ').split(' ').filter(Boolean);
  if (!words.length) return '';
  const lines: string[] = [];
  let current = '';
  for (const word of words) {
    if (!current) {
      current = word;
    } else if (current.length + 1 + word.length <= maxChars) {
      current = `${current} ${word}`;
    } else {
      lines.push(current);
      current = word;
    }
  }
  if (current) lines.push(current);
  return lines.join('\n');
}

function captionedClips(clips: readonly AudioClip[]): AudioClip[] {
  return clips
    .filter((clip) => !clip.muted && Boolean(clip.captionText?.trim()) && clip.duration > 0)
    .slice()
    .sort((left, right) => left.start - right.start || left.id.localeCompare(right.id));
}

export function buildSrt(clips: readonly AudioClip[]): string {
  const active = captionedClips(clips);
  if (!active.length) return '';
  return active
    .map((clip, index) => {
      const start = formatTimestamp(clip.start, ',');
      const end = formatTimestamp(clip.start + Math.max(0.2, clip.duration), ',');
      return `${index + 1}\n${start} --> ${end}\n${wrapCaption(clip.captionText ?? '')}`;
    })
    .join('\n\n') + '\n';
}

export function buildVtt(clips: readonly AudioClip[]): string {
  const active = captionedClips(clips);
  if (!active.length) return 'WEBVTT\n';
  const cues = active
    .map((clip) => {
      const start = formatTimestamp(clip.start, '.');
      const end = formatTimestamp(clip.start + Math.max(0.2, clip.duration), '.');
      return `${start} --> ${end}\n${wrapCaption(clip.captionText ?? '')}`;
    })
    .join('\n\n');
  return `WEBVTT\n\n${cues}\n`;
}

export function downloadSubtitles(
  clips: readonly AudioClip[],
  format: 'srt' | 'vtt',
  baseName: string,
): boolean {
  const content = format === 'srt' ? buildSrt(clips) : buildVtt(clips);
  if (!content.trim() || (format === 'vtt' && content.trim() === 'WEBVTT')) return false;
  const mime = format === 'srt' ? 'application/x-subrip;charset=utf-8' : 'text/vtt;charset=utf-8';
  const blob = new Blob([content], { type: mime });
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement('a');
  anchor.href = url;
  anchor.download = `${baseName}.${format}`;
  anchor.click();
  URL.revokeObjectURL(url);
  return true;
}
