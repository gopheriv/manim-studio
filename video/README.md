# Math2Motion Reel

Run `npm ci` and `npm run dev` from this folder to open the editable [Math2MotionReel composition](http://localhost:3000/Math2MotionReel) in Remotion Studio. Run `npm run lint` for linting and type checking.

The 1080 × 1920 composition runs for 412 frames at 30 fps (13.733 s). `src/cues.ts` drives the cuts, motion accents, elevator click and caption windows. The soundtrack starts at frame 0 at its supplied playback speed. The stereo WAV preserves the sample-trimmed excerpt with 4 ms and 8 ms edge fades to smooth the audio seam. The center-panned English dub and elevator click are separate, editable audio layers. Music gain is set for about 14 dB of separation during speech and eases up by 6 dB in the gaps.

The node graph and workflow panels are illustrations based on the repository's **Algebra · Shift a parabola** project and its generated Python. `manim-preview.py` is the compiler output for that graph with the Reel palette applied. The Scene preview plays the closing footage from its actual ManimCE Cairo render.

```sh
npx remotion render Math2MotionReel out/Manim-Studio-Reel.mp4 --crf=17 --pixel-format=yuv420p --audio-bitrate=256k
```

## Cue sheet

Source times refer to the supplied MP3. The audio excerpt starts at **52.182 s** and ends at **65.915 s**. Cue frames are rounded from each source time relative to the audio in-point.

| Source time (s) |   Frame | Visual event                                               |
| --------------: | ------: | ---------------------------------------------------------- |
|          52.191 |       0 | Opening hook and vertex                                    |
|          52.875 |      21 | Amber +2 elevator button clicks inward                     |
|          53.563 |      41 | Grid reveal                                                |
|          54.252 |      62 | Curve starts lifting                                       |
|          54.925 |      82 | Curve lands two units up as the dub says “Up”             |
|          57.694 |     165 | Vertex match-cuts to the Function Graph output port        |
|          58.377 |     186 | Wire reaches Shift. The x = 0 value highlights             |
|          59.066 |     207 | The y = 2 value highlights                                 |
|          60.423 |     247 | Compile and generated ManimCE Python                       |
|          61.126 |     268 | Render starts                                              |
|          61.815 |     289 | Finished ManimCE Scene preview                             |
|          63.186 |     330 | Manim Studio and call to action                            |
|          65.247 |     392 | Vertex-led grid wipe starts                                |
|          65.915 | 412 → 0 | Excerpt ends and playback restarts on the opening downbeat |
