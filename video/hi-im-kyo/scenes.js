const W = 1080;
const H = 1920;
const L = 142;
const R = 898;
const CX = (L + R) / 2;
const PAPER = '#f0ebdf';
const INK = '#263145';
const BLUE = '#43627d';
const LAVENDER = '#e2dce9';
const LIME = '#cbd69b';
const NAVY = '#222c3d';
const PALE = '#eae9e1';
const SANS = '"Inter", "Arial", sans-serif';
const MONO = '"JetBrains Mono", "Consolas", monospace';
const HAND = '"Kalam", "Segoe Print", cursive';
const SERIF = '"Instrument Serif", "Georgia", serif';
const TAU = Math.PI * 2;

const clamp = (x) => Math.min(1, Math.max(0, x));
const mix = (a, b, p) => a + (b - a) * p;
const progress = (t, from, to) => (1 - Math.cos(Math.PI * clamp((t - from) / (to - from)))) / 2;
const cue = (s, word) => s.words[word]?.start ?? 0.5 + word * 0.3;
const said = (s, word) => progress(s.t, cue(s, word), cue(s, word) + 0.12);

function rect(ctx, x, y, w, h, color) {
  ctx.fillStyle = color;
  ctx.fillRect(x, y, w, h);
}

function text(ctx, value, x, y, size, color = INK, { face = SANS, tracking = 0, align = 'left', italic = false } = {}) {
  ctx.font = `${italic ? 'italic ' : ''}${size}px ${face}`;
  ctx.fillStyle = color;
  ctx.textAlign = align;
  ctx.textBaseline = 'alphabetic';
  ctx.letterSpacing = `${tracking}px`;
  ctx.fillText(value, x, y);
  const width = ctx.measureText(value).width;
  ctx.letterSpacing = '0px';
  return width;
}

function caption(ctx, s, first, last, x, y, size, color, style = {}) {
  for (let i = first; i <= last; i++) {
    const p = said(s, i);
    const word = s.words[i]?.text ?? '';
    let width;
    layer(ctx, p, 5 * (1 - p), () => {
      width = text(ctx, word, x, y, size, color, style);
    });
    if (!width) break;
    x += width + size * 0.255;
  }
}

function label(ctx, value, x, y, color = BLUE, align = 'left') {
  text(ctx, value, x, y, 23, color, { face: MONO, tracking: 1.35, align });
}

function path(ctx, points, color, width = 1.8) {
  if (points.length < 2) return;
  ctx.beginPath();
  ctx.moveTo(...points[0]);
  for (const point of points.slice(1)) ctx.lineTo(...point);
  ctx.lineJoin = 'round';
  ctx.lineCap = 'round';
  ctx.lineWidth = width;
  ctx.strokeStyle = color;
  ctx.stroke();
}

function line(ctx, x, y, dx, dy, color, width) {
  path(ctx, [[x, y], [dx, dy]], color, width);
}

function trace(ctx, curve, p, color, width) {
  if (p <= 0) return;
  const count = Math.max(2, Math.ceil(p * 118));
  path(ctx, Array.from({ length: count + 1 }, (_, i) => curve(i * p / count)), color, width);
}

function dot(ctx, x, y, r, color) {
  ctx.beginPath();
  ctx.arc(x, y, r, 0, TAU);
  ctx.fillStyle = color;
  ctx.fill();
}

function layer(ctx, opacity, dy, draw) {
  if (opacity <= 0) return;
  ctx.save();
  ctx.globalAlpha *= opacity;
  ctx.translate(0, dy);
  draw();
  ctx.restore();
}

function star(ctx, x, y, scale, p, color = BLUE) {
  const marks = [[0, -26], [5, -6], [24, 1], [6, 7], [-1, 25], [-7, 7], [-24, -1], [-6, -7], [0, -26]];
  const length = (marks.length - 1) * clamp(p);
  const whole = Math.floor(length);
  const points = marks.slice(0, whole + 1);
  if (whole + 1 < marks.length) {
    const [a, b] = marks[whole];
    const [c, d] = marks[whole + 1];
    points.push([mix(a, c, length - whole), mix(b, d, length - whole)]);
  }
  path(ctx, points.map(([a, b]) => [x + a * scale, y + b * scale]), color, 2.7 * scale);
}

let texture;
function paper(ctx, color = PAPER, dark = false) {
  rect(ctx, 0, 0, W, H, color);
  if (!texture) {
    texture = new OffscreenCanvas(257, 257);
    const ctx2d = texture.getContext('2d');
    const pixels = ctx2d.createImageData(257, 257);
    let seed = 3391;
    for (let i = 0; i < pixels.data.length; i += 4) {
      seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0;
      const value = seed >>> 24;
      pixels.data[i] = pixels.data[i + 1] = pixels.data[i + 2] = value < 128 ? 0 : 255;
      pixels.data[i + 3] = Math.abs(value - 128) * 0.23;
    }
    ctx2d.putImageData(pixels, 0, 0);
  }
  ctx.save();
  ctx.globalAlpha *= dark ? 0.33 : 0.52;
  ctx.fillStyle = ctx.createPattern(texture, 'repeat');
  ctx.fillRect(0, 0, W, H);
  ctx.restore();
}

function folio(ctx, number, title, dark = false) {
  const color = dark ? '#c7d0df' : '#50657a';
  const rule = dark ? '#617088' : '#a2a8a7';
  label(ctx, 'kyo’s field notes', L, 337, color);
  label(ctx, `${number} / ${title}`, R, 337, color, 'right');
  line(ctx, L, 362, R, 362, rule);
}

function tape(ctx, x, y, angle, color, width = 100) {
  ctx.save();
  ctx.translate(x, y);
  ctx.rotate(angle);
  rect(ctx, -width / 2, -17, width, 34, color);
  line(ctx, -width / 2 + 5, 12, width / 2 - 5, 12, '#ffffff40');
  ctx.restore();
}

const BOOK = { x: L + 20, y: 664, w: R - L - 40, h: 528, left: 208, right: 832, axis: 1052 };

function notebook(ctx, opened, grid = 1) {
  const { x, y, w, h } = BOOK;
  const openedWidth = w * opened;
  rect(ctx, x + 9, y + 10, openedWidth, h, '#92897d32');
  rect(ctx, x, y, openedWidth, h, '#faf7ee');
  ctx.save();
  ctx.beginPath();
  ctx.rect(x, y, openedWidth, h);
  ctx.clip();
  rect(ctx, x, y, 39, h, '#eee7dc');
  line(ctx, x + 39, y, x + 39, y + h, '#b8aeb1');
  layer(ctx, grid, 0, () => {
    for (let i = 1; i <= 13; i++) {
      const gx = x + 46 + i * 48;
      line(ctx, gx, y + 77, gx, y + h - 44, '#d8e0df', 1);
    }
    for (let i = 0; i < 9; i++) {
      const gy = y + 77 + i * 48;
      line(ctx, x + 40, gy, x + w - 28, gy, '#d8e0df', 1);
    }
  });
  ctx.restore();
}

function plotPoint(u, shape = 0) {
  const parabola = BOOK.axis - 64 * (-2 + 4 * u) ** 2;
  const sine = 961 - 110 * Math.sin(TAU * u);
  return [mix(BOOK.left + 36, BOOK.right - 29, u), mix(parabola, sine, shape)];
}

function graph(ctx, axis, draw, shape, t) {
  const y = mix(BOOK.axis, 961, shape);
  const vertical = mix((BOOK.left + BOOK.right + 7) / 2, BOOK.left + 36, shape);
  line(ctx, BOOK.left, y, mix(BOOK.left, BOOK.right, axis), y, '#8298a9', 2.2);
  layer(ctx, axis, 0, () => line(ctx, vertical, 768, vertical, 1118, '#8298a9', 2.2));
  trace(ctx, (u) => plotPoint(u, shape), draw, BLUE, 4);
  if (draw > 0) {
    const [x, yy] = plotPoint(mix(draw, 0.83, progress(t, 1.5, 3.3) * shape), shape);
    dot(ctx, x, yy, 7.4, BLUE);
    dot(ctx, x, yy, 3.7, LIME);
  }
}

const editorLines = [
  ['from manim import *', '#c9bee8'],
  ['class Study(Scene):', '#dbe4eb'],
  ['    def construct(self):', '#dbe4eb'],
  ['        self.play(Create(Circle()))', '#d1dfa7'],
];

function editor(ctx, t) {
  rect(ctx, L + 20, 703, R - L - 40, 439, '#252e3e');
  rect(ctx, L + 20, 703, R - L - 40, 63, '#354055');
  dot(ctx, L + 43, 735, 5.4, LIME);
  label(ctx, 'study.py', L + 64, 743, '#ece9f0');
  label(ctx, 'python', R - 42, 743, '#bdc8d8', 'right');
  editorLines.forEach(([code, color], i) => {
    const shown = Math.ceil(code.length * clamp((t - 0.18 - i * 0.22) / 0.47));
    const y = 826 + i * 59;
    if (!shown) return;
    text(ctx, String(i + 1).padStart(2, '0'), L + 46, y, 25, '#a4b1c5', { face: MONO });
    text(ctx, code.slice(0, shown), L + 101, y, 29, color, { face: MONO });
  });
}

export default {
  intro(s) {
    const t = s.t;
    s.draw({}, (ctx) => {
      paper(ctx);
      const first = said(s, 0);
      const title = said(s, 2);
      layer(ctx, progress(t, 1.95, 2.68), 0, () => folio(ctx, '01', 'hello'));
      if (t < cue(s, 0) + 0.14 && Math.floor(t / 0.29) % 2 === 0) {
        rect(ctx, L + 13, 679, 5, 69, BLUE);
      }
      layer(ctx, first, 7 * (1 - first), () => text(ctx, 'hi,', L + 11, 750, 88, INK, { face: MONO, tracking: -3 }));
      let x = L + 9;
      for (const [i, word] of [[1, "i'm"], [2, 'kyo!']]) {
        const p = progress(t, cue(s, i), cue(s, i) + 0.32);
        ctx.save();
        ctx.font = `145px ${HAND}`;
        const width = ctx.measureText(word).width;
        ctx.beginPath();
        ctx.rect(x - 7, 756, (width + 16) * p, 202);
        ctx.clip();
        text(ctx, word, x, 900, 145, BLUE, { face: HAND });
        ctx.restore();
        x += width + 34;
      }
      trace(ctx, (u) => [L + 14 + 454 * u, 920 + 13 * Math.sin(Math.PI * u) - 6 * u],
        progress(t, cue(s, 2) + 0.23, cue(s, 2) + 0.76), BLUE, 3.7);
      star(ctx, 742, 805, 1.26, progress(t, cue(s, 2) + 0.2, cue(s, 2) + 0.75));
      layer(ctx, title * progress(t, 2.08, 2.79), 7 * (1 - title), () => {
        tape(ctx, L + 48, 1040, -0.125, '#d0d9a8bd', 71);
        label(ctx, 'mathematics, ai & creative code', L + 100, 1047);
      });
    });
    s.sound('assets/pencil.wav', { at: cue(s, 1) + 0.13, volume: 0.18 });
  },

  notebook(s) {
    const t = s.t;
    const math = said(s, 2);
    const settle = progress(t, cue(s, 2), cue(s, 2) + 0.62);
    s.draw({}, (ctx) => {
      paper(ctx);
      folio(ctx, '02', 'notebook');
      caption(ctx, s, 0, 1, L, 462, 53, INK);
      layer(ctx, math, 11 * (1 - settle), () => {
        text(ctx, 'mathematics.', L, 575, mix(78, 94, settle), INK, { tracking: -4.5 });
      });
      const open = progress(t, 0.02, 0.68);
      notebook(ctx, open);
      layer(ctx, open, 0, () => tape(ctx, 746, 665, 0.095, '#d3dca8bc', 108));
      const intoAxis = progress(t, 1.44, 2.19);
      layer(ctx, math * (1 - intoAxis), 0, () => {
        const x = mix(L + 3, BOOK.left, intoAxis);
        const y = mix(601, BOOK.axis, intoAxis);
        line(ctx, x, y, x + 476 * settle, y, BLUE, 3);
      });
      const equation = progress(t, 1.87, 2.49);
      layer(ctx, equation, 6 * (1 - equation), () => {
        text(ctx, 'y = x²', 242, 745, 60, BLUE, { face: HAND });
        label(ctx, 'fig. 01', 806, 742, BLUE, 'right');
      });
      graph(ctx, intoAxis, progress(t, 2.2, 3.53), 0, t);
      layer(ctx, progress(t, 3.1, 3.7), 0, () => {
        text(ctx, 'a curve on paper', 608, 1152, 36, BLUE, { face: HAND });
      });
    });
    s.sound('assets/page.wav', { at: 0.05, volume: 0.29 });
    s.sound('assets/pencil.wav', { at: 2.2, volume: 0.26 });
  },

  motion(s) {
    const t = s.t;
    const move = cue(s, 5);
    const morph = progress(t, cue(s, 4) - 0.12, move + 0.55);
    const showClip = progress(t, 3.38, 3.88);
    s.draw({}, (ctx) => {
      paper(ctx);
      folio(ctx, '03', 'motion');
      layer(ctx, 1 - progress(t, cue(s, 4), cue(s, 4) + 0.16), 0, () => {
        caption(ctx, s, 0, 3, L, 545, 75, INK, { tracking: -2.6 });
      });
      const eq = said(s, 4);
      layer(ctx, eq, 8 * (1 - eq), () => {
        text(ctx, 'equations', L, 552, 108, INK, { face: SERIF, italic: true });
      });
      const travel = progress(t, move, move + 1.09);
      layer(ctx, said(s, 5), 0, () => {
        const [wx, wy] = plotPoint(mix(0.61, 0.89, travel), 1);
        text(ctx, 'move.', wx - 6, 543 + (wy - 961) * 0.34, 81, BLUE,
          { face: SERIF, italic: true, align: 'center' });
      });
      notebook(ctx, 1, 1 - showClip * 0.67);
      tape(ctx, 746, 665, 0.095, '#d3dca8bc', 108);
      layer(ctx, 1 - showClip, 0, () => {
        graph(ctx, 1, 1, morph, t);
        layer(ctx, 1 - morph, 0, () => text(ctx, 'y = x²', 242, 745, 60, BLUE, { face: HAND }));
        layer(ctx, morph, 0, () => text(ctx, 'y = sin(x)', 242, 745, 60, BLUE, { face: HAND }));
        label(ctx, 'fig. 01', 806, 742, BLUE, 'right');
        layer(ctx, 1 - progress(t, 0.14, 0.58), 0, () => {
          text(ctx, 'a curve on paper', 608, 1152, 36, BLUE, { face: HAND });
        });
      });
      layer(ctx, showClip, 0, () => label(ctx, 'manim  /  circle study', L + 81, 1160));
    });
    s.clip('assets/manim-circle.mp4', {
      x: CX + 11, y: 921, w: 629, h: 354,
      at: 3.42, speed: 1.02, enter: 'fade', dur: 0.48,
      radius: 0, shadow: false, camera: false,
    });
    s.sound('assets/resolve.wav', { at: 3.54, volume: 0.19 });
  },

  projects(s) {
    const t = s.t;
    const explain = cue(s, 4);
    const reveal = progress(t, 1.82, 2.66);
    s.draw({}, (ctx) => {
      paper(ctx);
      folio(ctx, '04', 'projects');
      layer(ctx, 1 - progress(t, explain, explain + 0.10), 0, () => {
        caption(ctx, s, 0, 0, L, 452, 63, INK);
        const count = Math.ceil(8 * clamp((t - cue(s, 1)) / 0.19));
        if (count > 0) text(ctx, 'building'.slice(0, count), L + 134, 452, 63, BLUE, { face: MONO, tracking: -2 });
      });
      layer(ctx, said(s, 2) * (1 - progress(t, explain, explain + 0.10)), 0, () => {
        tape(ctx, L + 103, 518, -0.085, '#e3dcea', 215);
        rect(ctx, L, 486, 204, 75, '#e3dcea');
        text(ctx, 'little', L + 25, 546, 60, INK, { tracking: -2 });
        layer(ctx, said(s, 3), 6 * (1 - said(s, 3)), () => {
          rect(ctx, L + 190, 509, 230, 73, '#dce2be');
          text(ctx, 'tools', L + 223, 564, 60, INK, { tracking: -2 });
          const arrow = progress(t, cue(s, 3), cue(s, 3) + 0.25);
          trace(ctx, (u) => [L + 164 + 109 * u, 489 - 33 * Math.sin(Math.PI * u)], arrow, BLUE, 2.4);
          layer(ctx, arrow, 0, () => path(ctx, [[L + 260, 480], [L + 273, 489], [L + 259, 496]], BLUE, 2.4));
        });
      });
      caption(ctx, s, 4, 6, L, 550, 74, INK, { tracking: -2.8 });
      layer(ctx, 1 - reveal, -14 * reveal, () => editor(ctx, t));
    });

    const cardX = L + 20;
    const cardW = R - L - 40;
    const cardH = 191;
    const artW = 280;
    [0, 1].forEach((i) => {
      const p = progress(t, 2.12 + 0.32 * i, 2.82 + 0.32 * i);
      const shift = 17 * (1 - p);
      const y = 702 + i * 221;
      s.draw({}, (ctx) => layer(ctx, p, shift, () => {
        rect(ctx, cardX + 7, y + 8, cardW, cardH, '#9a8f7e39');
        rect(ctx, cardX, y, cardW, cardH, i === 0 ? '#fbf7ed' : LAVENDER);
        tape(ctx, cardX + 20, y + 8, -0.24, i === 0 ? '#cbd69bcf' : '#bfcdd9d9', 83);
        label(ctx, i === 0 ? '01  /  animation' : '02  /  physics', cardX + 31, y + 59);
        text(ctx, i === 0 ? 'Manim Studio' : 'PhysLab', cardX + 30, y + 124, 48, INK, { tracking: -1.8 });
        if (i === 1) {
          const a = R - 20 - artW + 18;
          const b = y + 147;
          rect(ctx, a - 18, y, artW, cardH, '#cddce2');
          line(ctx, a, b, a + 244, b, '#8799a8');
          const trajectory = (u) => [a + 240 * u, b - 367 * u * (1 - u)];
          trace(ctx, trajectory, 1, BLUE, 3.0);
          const [dx, dy] = trajectory(mix(0.15, 0.91, progress(t, 2.8, 5.62)));
          line(ctx, dx, dy, dx, b, '#8195a6');
          dot(ctx, dx, dy, 7, '#718253');
        }
      }));
      if (i === 0) {
        s.image('assets/manim-parabola.png', {
          x: R - 20 - artW / 2, y: y + cardH / 2 + shift, w: artW, h: cardH,
          fit: 'cover', at: 2.12, enter: 'none', opacity: p, radius: 0, shadow: false, camera: false,
        });
      }
    });
    s.draw({}, (ctx) => layer(ctx, progress(t, 5.67, 6), 0, () => paper(ctx, NAVY, true)));
    s.sound('assets/key.wav', { at: 0.22, volume: 0.26 });
    s.sound('assets/key.wav', { at: 0.47, volume: 0.21 });
    s.sound('assets/key.wav', { at: cue(s, 1) + 0.06, volume: 0.19 });
    s.sound('assets/page.wav', { at: 2.1, volume: 0.24 });
  },

  process(s) {
    const t = s.t;
    const second = cue(s, 3);
    const retry = cue(s, 5) + 0.22;
    const clear = progress(t, retry, retry + 0.35);
    const solved = progress(t, 3.48, 3.86);
    const arrive = progress(t, 0.04, 0.39);
    s.draw({}, (ctx) => {
      paper(ctx, NAVY, true);
      layer(ctx, arrive, 0, () => folio(ctx, '05', 'trial & error', true));
      layer(ctx, 1 - progress(t, second, second + 0.13), 0, () => {
        caption(ctx, s, 0, 2, L, 548, 64, '#d1dfa8', { tracking: -1.8 });
        layer(ctx, said(s, 2), 0, () => {
          path(ctx, [[L + 4, 588], [L + 16, 599], [L + 42, 573]], LIME, 3.7);
        });
      });
      const drop = 12 * progress(t, second, second + 0.4);
      layer(ctx, 1, drop, () => caption(ctx, s, 3, 5, L, 548, 64, PALE, { tracking: -1.8 }));
      layer(ctx, said(s, 5), drop, () => {
        line(ctx, L + 8, 576, L + 28, 596, '#e3ada7', 3.4);
        line(ctx, L + 28, 576, L + 8, 596, '#e3ada7', 3.4);
      });

      const fail = progress(t, second - 0.04, second + 0.25);
      layer(ctx, arrive * (1 - clear), 8 * (1 - arrive) - 8 * clear, () => {
        const x = L + 20 + (t >= retry && t < retry + 0.095 ? 6 : 0);
        rect(ctx, x, 732, 716, 383, '#192131');
        rect(ctx, x, 732, 716, 62, '#313c50');
        label(ctx, 'terminal', x + 27, 772, '#c4d0df');
        text(ctx, '$ manim study.py Study', x + 27, 860, 34, PALE, { face: MONO });
        layer(ctx, fail, 4 * (1 - fail), () => {
          text(ctx, "NameError: name 'axes' is not defined", x + 27, 936, 28, '#e3ada7', { face: MONO });
          rect(ctx, x + 29, 984, 8, 23, '#cfaaa8');
        });
      });
      layer(ctx, solved, 0, () => {
        dot(ctx, L + 27, 1172, 5.5, LIME);
        label(ctx, 'render complete  /  parabola study', L + 47, 1180, '#d9e1ed');
      });
    });
    s.clip('assets/manim-parabola.mp4', {
      x: CX, y: 936, w: 716, h: 403, at: 3.53, speed: 0.93, dur: 0.30,
      enter: 'fade', radius: 0, shadow: false, camera: false,
    });
    s.draw({}, (ctx) => layer(ctx, progress(t, 4.73, 5), 0, () => paper(ctx)));
    s.sound('assets/retry.wav', { at: second + 0.05, volume: 0.22 });
    s.sound('assets/key.wav', { at: retry - 0.07, volume: 0.25 });
    s.sound('assets/resolve.wav', { at: 3.59, volume: 0.20 });
  },

  closing(s) {
    const t = s.t;
    const fold = progress(t, 0.28, 2.39);
    const sign = progress(t, 2.43, 2.89);
    const endOfCopy = progress(t, 2.21, 2.53);
    s.draw({}, (ctx) => {
      paper(ctx);
      layer(ctx, progress(t, 0.11, 0.49) * (1 - sign), 0, () => folio(ctx, '06', 'to be continued'));
      layer(ctx, 1 - endOfCopy, 0, () => {
        caption(ctx, s, 0, 3, L, 522, 72, INK, { tracking: -2.5 });
        caption(ctx, s, 4, 6, L, 609, 83, BLUE, { tracking: -3 });
      });
      const settle = (u) => [
        CX + mix(335, 45, fold) * (2 * u - 1),
        mix(940, 849, fold) - mix(98, 5, fold) * Math.sin(TAU * u),
      ];
      layer(ctx, (1 - fold) * progress(t, 0, 0.39), 0, () => {
        line(ctx, CX - 335, 940, CX + 335, 940, '#a9b4b9');
        trace(ctx, settle, 1, BLUE, 3.3);
      });
      layer(ctx, progress(t, 1.55, 2.43), 0, () => {
        dot(ctx, CX - 42, 849, 8, BLUE);
        dot(ctx, CX, 849, 7, '#a192b2');
        dot(ctx, CX + 42, 849, 7, '#859260');
      });
      layer(ctx, sign, 12 * (1 - sign), () => {
        text(ctx, '@kyodoescoding', CX - 16, 968, 73, INK, { align: 'center', tracking: -2.5 });
        star(ctx, CX + 277, 922, 0.74, progress(t, 2.69, 3.22));
      });
    });
  },
};
