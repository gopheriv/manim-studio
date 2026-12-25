---
name: ui-method
description: How to design and build UI that looks finished instead of AI-made. The standard for all UI work. Use whenever designing, building, changing or reviewing any UI, including starting a new screen, redesigning an app, making a clickable mockup, or when a UI looks "off", empty, too bold or generic.
---

# UI method

The look comes from four habits, not from a clever prompt:

1. Copy the feel of real references. Never invent a style.
2. Write the rules down as numbers before building.
3. Look at screenshots every round and list concrete fixes.
4. When the same mistake comes back, make a script fail on it.

## 1. Before any code

- **Collect 3 to 8 references** the owner of the product likes: screenshots and links. The newest ones win. Throw older ones away, or they leak back in.
- **Ask what they hate.** Turn each complaint into a hard rule. Ours were: no empty space, the main screen fits without scrolling, no bold menu.
- **Write one `DESIGN.md`** with exact values: colours, text sizes, weights, corner sizes, spacing, motion. Section 2 is a good starting point.
- **Prepare real content.** Real names, real numbers, realistic lengths, the real language. Never lorem ipsum, never invented statistics. Keep it in one data file so a number is the same on every screen.
- **Start from an existing component kit** and keep its licence file. We use the free [UI Stacks kit](https://github.com/nazmijavier/uistacks) (MIT). Rebuild paid pieces by hand from what you can see. Do not copy their code.

### The references behind our look

Everything comes from **[uistacks.dev](https://uistacks.dev/)**. Open these in dark mode and click around, because half of the look is in the motion:

| Page | What we took from it |
|---|---|
| [stacks-agents](https://uistacks.dev/templates/stacks-agents) | The frame: sidebar, header, how cards fill a wide screen |
| [assistant-start](https://uistacks.dev/blocks/assistant-start) | The start screen with the big greeting and message box |
| [chat-app](https://uistacks.dev/blocks/chat-app) | The chat and how new words appear |
| [profile-settings](https://uistacks.dev/blocks/profile-settings) | Settings |
| [no-results](https://uistacks.dev/blocks/no-results) | Empty search |
| [suggestions](https://uistacks.dev/components/suggestions) | Quick reply chips |
| [clarifying-question](https://uistacks.dev/components/clarifying-question) | Questions with answer buttons |
| [attachment](https://uistacks.dev/components/attachment) | Photo and file chips |
| [hour-heatmap](https://uistacks.dev/components/hour-heatmap) | The activity chart |

If your product has its own references, use those instead. The method stays the same.

## 2. Starting values

Change them to match your references, but always write down a full set.

| Thing | Dark | Light |
|---|---|---|
| Page | `#1a1a1a` | `#f4f4f5` |
| Card | `#292929` | `#ffffff` |
| Active row | `#1f1f1f` | `#f4f4f5` |
| Border | `#3a3a3a` | `#e4e4e7` |
| Text | `#ededed` | `#18181b` |
| Second text | `#aaaaaf` | `#535358` |
| Accent (one only) | `#216ef4` | `#1e6af1` |

- **Text:** Inter. Rows and body 14px, chat text 15 to 16px, secondary 12 to 13px.
- **Weight:** 400 by default. 500 for titles, row names and buttons. 600 for the one big greeting on a page. Nothing else is bold, and the menu never is.
- **Big numbers:** 28 to 32px, weight 500, `tabular-nums`.
- **Corners:** row 12, input 14, panel 16, card 20, frame 24. Buttons and chips are full pills.
- **Space:** 12 to 16px between cards, 24 to 28px page padding. Phone: 12px at the sides.
- **Colour has a job.** Green, yellow and red mean a state. A dot, badge or number that means nothing gets removed.
- **Motion:** 150 to 250 ms, ease-out. Cards fade in and rise 6px, 40 ms apart, once per page. Hover lifts 1px. No pulsing, no glow. Respect `prefers-reduced-motion`.

## 3. Layout rules

- Fill the frame. No narrow column floating in the middle of a wide screen, and no empty band taller than 64px on a working screen.
- A short form is a short card. Never stretch a card just to fill the page.
- What the user needs today is visible without scrolling at 1440x900.
- No card inside a card inside a card. One panel per block of content.
- Say each thing once: one title, one breadcrumb, one label.
- Unknown data shows nothing. No "N/A", no dash, no empty row.
- The phone version is designed, not squeezed: the sidebar becomes a sheet, chips scroll in one row, nothing overflows sideways.
- Hide internal ids and codes.

## 4. The loop

Repeat until a round finds nothing worth fixing. Expect 5 to 8 rounds.

1. **Build** one group of screens. Include every state: loading, empty, error, success, hover, focus, disabled.
2. **Screenshot** every screen at 1440x900, 1920x1080 and 390x844, in dark and light.
3. **Judge** each screenshot next to its reference. The builder does not judge its own work: use another person, a fresh session or a stronger model. Builders are too kind to themselves.
4. **Write numbered fixes** that can be checked. "Row titles are 600, make them 500", not "improve the typography". Old fixes stay in force for every later screen.
5. **Script the repeats.** A rule broken twice goes into `check-ui.mjs`. AI follows what a script enforces and forgets what a sentence asks.
6. **One polish pass at the end** with your best model, once everything is clickable: compare with the references side by side, list the differences, fix them.

Show the owner only complete, judged work.

## 5. New features: mockup first

1. Look at how people use the screen today and what is hard about it.
2. Pick the few ideas with the most use times help. Drop decoration.
3. Build them as a clickable page with real content, today's version beside the new one. It should open with a double click.
4. The owner clicks and says yes, no or change. Nothing goes into the real app before that.
5. Build it in the real app and try it end to end there: second use, reload, going back, phone, the other language. A mockup proves the look, not the feature.

## 6. What to look for when judging

- Too much bold. This is the most common AI mistake.
- Empty space inside stretched cards or under the content.
- Dots, badges and icons that mean nothing.
- The same information twice.
- Text cut in the middle of a word, or wrapped where one line fits.
- Numbers that disagree between two screens.
- Buttons that do nothing.
- Colours outside the token list.
- Marketing words, exclamation marks, "✨ New".
- A layout that only works with short text. Try the longest real name.

## 7. The check script

`check-ui.mjs` takes screenshots and fails on heavy text, sideways overflow, empty bands, browser errors, dead buttons and a theme that does not change.

```
npm i -D playwright
npx playwright install chromium
node path/to/check-ui.mjs http://localhost:5173 --routes /,/settings --fill / --walk
```

- `--routes` lists the pages. For hash routing write `#/settings`.
- On Windows use PowerShell. Git Bash rewrites `/` into a folder path, so put `MSYS_NO_PATHCONV=1` in front of the command there.
- `--fill` lists the pages that must not leave an empty band.
- `--theme-storage` is for an app that saves its own light/dark choice: the localStorage key, and after a colon the field when the value is JSON (`my-app.settings:theme`). Without it such an app is captured twice in the same theme.
- `--walk` clicks every button and link. **Use it only on a mockup or with test data:** it will also click "Delete".
- Mark the one big greeting with `data-weight="greeting"`. An `h1` is allowed too. Mark the logo and its name with `data-weight="brand"`.

Passing means the rules hold. It does not mean the screen looks good. Look at the screenshots.

## 8. Prompts to copy

**Start:**
> Read SKILL.md. Here are my references: [images, links]. What I hate: [list]. Write DESIGN.md with exact values taken from the references, then wait for my OK before you build.

**Build:**
> Build [screen] by DESIGN.md with the real data in [file]. Include all states. Run check-ui.mjs, open your own screenshots, fix what is wrong, then report.

**Judge (fresh session):**
> You did not build this. Compare each screenshot with its reference. Write numbered fixes with exact values, worst first. Do not praise.
