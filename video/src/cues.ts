export const fps = 30;
export const sourceStart = 2301226 / 44100;
export const sourceEnd = 2906866 / 44100;
export const duration = Math.round((sourceEnd - sourceStart) * fps);

export const cues = {
  open: [52.191, "Opening hook and vertex"],
  punch: [52.875, "Amber +2 elevator button clicks inward"],
  pullback: [53.563, "Grid reveal"],
  lift: [54.252, "Curve starts lifting"],
  land: [54.925, "Curve lands two units up. Ruler and answer appear"],
  graph: [57.694, "Vertex match-cuts to Function Graph output port"],
  shiftX: [58.377, "Wire reaches Shift. x = 0 highlights"],
  shiftY: [59.066, "y = 2 highlights"],
  compile: [60.423, "Compile and generated ManimCE Python"],
  render: [61.126, "Render starts"],
  preview: [61.815, "Finished ManimCE Scene preview"],
  title: [63.186, "Manim Studio and call to action"],
  wipe: [65.247, "Vertex-led grid wipe starts"],
} as const;

export const at = (cue: keyof typeof cues) =>
  Math.round((cues[cue][0] - sourceStart) * fps);

export const speech = [
  { start: 0.15, end: 1.9 },
  { start: at("land") / fps, end: 5.2 },
  { start: 5.55, end: 7.8 },
  { start: 11.05, end: 12.8 },
] as const;

export const captions = [
  { ...speech[0], text: "What does plus two move?" },
  { start: speech[1].start, end: 3.58, text: "Up it goes." },
  { start: 3.58, end: speech[1].end, text: "Same shape, two units higher." },
  { ...speech[2], text: "One Shift node makes it move." },
  { ...speech[3], text: "Build it in Manim Studio." },
] as const;
