# Manim Studio design: Instrument

The approved look of the editor. The source is the owner's draft `Manim Studio · Instrument.html` (December 2026); every value here is
taken from it. `apps/web/src/styles/tokens.css` holds the same values. If the two disagree, this file is right.

The editor is a measuring instrument: rulers, gauges, wires that carry light, and one orange time cursor shared by every view.

## Colours

| Token | Job | Dark | Light |
|---|---|---|---|
| `--gap` | Lines between panels | `#07090b` | `#a9b4ba` |
| `--panel` | Panels, blocks | `#12171b` | `#f6f8f8` |
| `--head` | Top bar, rail, section heads, status bar | `#161c21` | `#e8edee` |
| `--view` | Behind the stage and the graph | `#0b0f12` | `#e9eef0` |
| `--field` | Inputs, code, logs | `#0c1013` | `#ffffff` |
| `--hover` | Hover | `#1f272d` | `#e0e4e7` |
| `--sel` | Selected row or block | `#16332f` | `#c9e4e0` |
| `--line` | Hairline inside a panel | `#1c242a` | `#dce0e3` |
| `--border` | Border | `#27313a` | `#c5cbd0` |
| `--strong` | Strong border, ruler ticks | `#3f4c57` | `#8f989f` |
| `--text` | Text | `#e6e4dc` | `#1a1e22` |
| `--second` | Second text | `#98a4ac` | `#505a63` |
| `--accent` | Selection, focus, active tab | `#46b8a7` | `#14756a` |
| `--fill` / `--fill-hover` | The one filled button | `#1b7468` / `#1f7e71` | `#14695f` / `#0f574e` |
| `--now` | The present moment: cursor, held value, spoken word | `#ff7a55` | `#c93d16` |
| `--ivory` | Slider thumbs, played sound | `#ece7da` | `#1f2a30` |
| `--wire` | Wire at rest | `#46535d` | `#8b99a2` |
| `--good` `--warn` `--bad` | States | `#5cb98a` `#d8a548` `#f07f78` | `#1b7a4b` `#8a5a0c` `#b3261e` |

- Orange (`--now`) is only ever the present moment. Teal is only ever selection or the main action.
- An object keeps its own colour everywhere: stage, block, wire, timeline clip, live value. It is passed down as `--tint`.
- Chapters use the muted tints in `apps/web/src/chapters.ts`.

## Text

- `--sans`: IBM Plex Sans, then Segoe UI. 13px on 18px. Secondary 12px. Nothing is smaller than 12px.
- `--mono`: JetBrains Mono, 12px, tabular numbers. Every number, time and code line.
- `--math`: STIX Two Text italic, then Georgia. Symbols, chapter names and spoken words only.
- The clock is 20px mono. Weight is 400; 500 for the brand, the block name, section heads, the active tab and Render. Nothing is bolder.
- No capitals for decoration and no letter spacing.

## Shape and space

- Corners 2px; 3px for blocks, chapters and toolbars. Only the play button, jog wheel, ports and handles are round.
- Top bar 40, rail 52, drawer 236, properties 272, status bar 24, panel head 30, transport 48, live value 54, track 26.
- Buttons and inputs are 26 high. 12px at the sides of a panel. 1px between panels.
- Motion: 120 ms ease-out for colour, 240 ms for panels, none with `prefers-reduced-motion`. Wires only move with the time cursor.

## Layout

- **Stage / Split / Graph** (keys 1, 2, 3) share one frame: rail, drawer, stage and graph, timeline, properties.
- The rail opens one drawer at a time: Blocks or Ask. It is closed until asked for.
- The stage has rulers in the units of the scene's axes, one toolbar for the selected object, and the live values under the transport.
- The timeline has chapters, then the voice with its words, then one track for each animation.
- Under 900px the panels stack in one column and the page scrolls.

## Data that is not known

- Word times are estimated from the caption and the loudness of the voice. The voice row says so.
- Without a voice clip there is no voice row; without chapters there is no chapter row.
- A live value that cannot be worked out shows what it accepts, not a wrong number.
