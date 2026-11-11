# Math2Motion: Put Math in Motion

This 16:9 Explainroo project follows the bundled **Algebra · Shift a parabola**
example. The Chrome recording and editor stills show the real application. The
parabola video is the MP4 rendered by Manim Studio, with its shift excerpt
retimed and the final frame held to match the narration.

- `script.md`: narration and animation cues.
- `scenes.js`: visual layout and path morphs.
- `assets/`: editor footage, stills, and Manim output.
- `capture-demo.mjs`: records a fresh browser session against a running local
  editor. Use a disposable project database for capture, since loading the
  example creates an editable copy.

From the repository root, use `npx --yes explainroo voice video/math2motion-morph`,
then `npx --yes explainroo render video/math2motion-morph`. The MP4 and its
subtitle, chapter, and cover files go in `out/`.
