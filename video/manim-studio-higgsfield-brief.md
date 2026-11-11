# Manim Studio Reel for Higgsfield

## Full-film prompt

Create one vertical Math2Motion Reel for Manim Studio. The viewer should see that adding 2 to the output of a parabola moves every point straight up by two grid units, and that a single Shift node performs the move. Target 412 frames at 30 fps, 1080 × 1920, running 13.733 seconds. Frame numbers are zero-based and refer to the final edit.

Build the film around a dark navy blueprint grid, cool white type, a thin teal parabola and one physical amber elevator button. The vertex has a small amber glow with a crisp core. Carry that point through the chart, graph port and end card. Keep the math and captions readable at phone size, with room for Reel controls. Use clear camera moves, short settles and hard cuts on the workflow hits. The curve keeps its shape and x-position throughout the lift. Use one square grid step per unit in both axes.

| Frame | Picture and motion |
| ---: | --- |
| 0 | Open on “What does +2 move?” above “y = x²”. The vertex at (0, 0) glows like an elevator indicator. |
| 21 | The amber “+2” button sinks into its housing on the beat, then releases. |
| 41 | Pull back to reveal the coordinate grid. Keep the vertex as the visual anchor. |
| 62–82 | The teal curve rises vertically. Land at (0, 2) on frame 82 and change the equation to “y = x² + 2”. Leave the original curve as a faint outline. Mark the two equal grid intervals from y = 0 to y = 2 and hold “Same shape. Two units up.” |
| 165 | Match the position and glow of the landed vertex to the Function Graph output port. Follow its wire to the Shift input. |
| 186 | Highlight “x = 0” on Shift. |
| 207 | Highlight “y = 2” on Shift. |
| 247 | Hard cut to “Compile”. Show the generated ManimCE Python shift `RIGHT * 0.0 + UP * 2.0`. |
| 268 | Hard cut to “Render”. Let the progress indicator advance toward completion. |
| 289 | Hard cut to “Scene preview”. Play the real ManimCE preview footage and give the finished `y = x² + 2` result a readable hold. |
| 330 | Reveal “Manim Studio” and “Build your first scene.” Use the teal curve and the same glowing vertex to tie the card to the opening. |
| 392 | Expand a circular grid wipe from the glowing vertex. Restore the exact opening layout by the last frame so the picture loops directly to frame 0. |

Use a warm, curious English voice with clear diction and short pauses. Center the voice. Say “plus two” in words and use only the scripted narration. Caption the spoken English in short readable lines, splitting the second line after “Up it goes.”

| Reel time | Dub |
| --- | --- |
| 0.15–1.90 s | “What does plus two move?” |
| 2.73–5.20 s | “Up it goes. Same shape, two units higher.” Start the word “Up” on the bass hit at frame 82. |
| 5.55–7.80 s | “One Shift node makes it move.” |
| 11.05–12.80 s | “Build it in Manim Studio.” |

Use the supplied `addiction (Slowed).mp3` excerpt from 52.182 to 65.915 seconds at its existing speed, starting at frame 0. Keep music about 14 dB below the voice during speech and ease it up in the gaps. Place one quiet mechanical click at frame 21. Preserve the music phrase and let the seam return cleanly to the opening downbeat.

## Settings and asset handoff

- Intended model is the strongest available Seedance model over Higgsfield MCP. Check the live schema and account access for one vertical 1080p job. Verify native duration and fps before choosing export settings.
- The [canonical cue list](src/cues.ts) and [measured cue sheet](README.md#cue-sheet) define the edit. Use [the prepared soundtrack excerpt](public/addiction-slowed-excerpt.wav), [the centered dub](public/english-dub.wav), and [the button click](public/elevator-click.wav) as the audio sources. The excerpt retains the original speed and has 4 ms and 8 ms edge fades.
- Use [the actual ManimCE clip](public/manim-parabola.mp4) at frames 289–329. The node, Compile and Render panels can be stylized. The preview must preserve the rendered source footage. Bind audio and video as source media through supported placement or finishing controls. Treat reference conditioning alone as insufficient for exact audio, exact frame cues, or unchanged ManimCE footage.
- Use the existing [Remotion master](out/Manim-Studio-Reel.mp4) to review timing and the loop.

## Production status

Higgsfield completed one Seedance 2.5 video edit at native 720p and 24 fps. The native 1080p request was rejected for insufficient credits. The reference was a smaller copy of the full Remotion master with guide audio. The [job record](out/Manim-Studio-Higgsfield-job.json) contains the exact submitted prompt and settings.

The [finished Reel](out/Manim-Studio-Reel-Higgsfield.mp4) is 1080 × 1920 with 412 frames at 30 fps. The generated shots were aligned to the original cues. The final edit uses the original ManimCE insert, English captions, opening frame and circular wipe. The original audio stream matches byte for byte. The loop decoded across two seams, and the first and last frames match visually. The dub passed a low-volume mono simulation in the original master. Listening on a physical phone remains open.
