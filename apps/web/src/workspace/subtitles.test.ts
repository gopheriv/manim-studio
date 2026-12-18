import { describe, expect, it } from 'vitest';
import type { AudioClip } from '../types';
import { buildSrt, buildVtt } from './subtitles';

function makeClip(overrides: Partial<AudioClip>): AudioClip {
  return {
    id: 'clip-1',
    label: 'Narration',
    kind: 'voiceover',
    assetId: 'asset-1',
    start: 0,
    trimStart: 0,
    duration: 2,
    volume: 1,
    fadeIn: 0,
    fadeOut: 0,
    muted: false,
    captionText: 'Hello world.',
    ...overrides,
  };
}

describe('subtitles', () => {
  it('formats ordered SRT and WebVTT cues and skips muted or uncaptioned clips', () => {
    const clips: AudioClip[] = [
      makeClip({
        id: 'c2',
        start: 3.5,
        duration: 2.25,
        captionText: 'A long line of math narration that wraps cleanly across two caption lines.',
      }),
      makeClip({ id: 'c1', start: 0.5, duration: 1.5, captionText: 'Intro cue.' }),
      makeClip({ id: 'c3', start: 6, duration: 1, muted: true, captionText: 'Muted line.' }),
      makeClip({ id: 'c4', start: 0, duration: 8, kind: 'music', captionText: null }),
    ];

    const srt = buildSrt(clips);
    expect(srt).toContain('1\n00:00:00,500 --> 00:00:02,000\nIntro cue.');
    expect(srt).toContain('2\n00:00:03,500 --> 00:00:05,750\nA long line of math narration that wraps\ncleanly across two caption lines.');
    expect(srt).not.toContain('Muted line.');

    const vtt = buildVtt(clips);
    expect(vtt.startsWith('WEBVTT\n\n')).toBe(true);
    expect(vtt).toContain('00:00:00.500 --> 00:00:02.000\nIntro cue.');
    expect(vtt).toContain('00:00:03.500 --> 00:00:05.750');
    expect(vtt).not.toContain('Muted line.');
  });

  it('returns empty SRT and minimal WEBVTT header when no captioned clips are active', () => {
    const clips: AudioClip[] = [
      makeClip({ muted: true, captionText: 'Hidden' }),
      makeClip({ id: 'c2', captionText: '   ' }),
    ];
    expect(buildSrt(clips)).toBe('');
    expect(buildVtt(clips)).toBe('WEBVTT\n');
  });
});
