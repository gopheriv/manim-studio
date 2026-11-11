const W = 1080;
const H = 1920;
const L = 128;
const R = 906;
const MID = (L + R) / 2;
const TAU = Math.PI * 2;
const cream = '#f1ede2';
const ink = '#242936';
const blue = '#d9e4e7';
const graphite = '#3c526b';
const slate = '#232b39';
const dark = '#191f2a';
const light = '#eeeae0';
const lavender = '#e3deeb';
const lime = '#d2df9d';
const sans = '"Inter", "Arial", sans-serif';
const mono = '"JetBrains Mono", "Consolas", monospace';
const serif = '"Instrument Serif", "Georgia", serif';

const mix = (a, b, p) => a + (b - a) * p;
const clamp = (p) => Math.min(1, Math.max(0, p));
const ease = (p) => (1 - Math.cos(Math.PI * clamp(p))) / 2;
const ramp = (t, from, to) => ease((t - from) / (to - from));

function text(ctx, value, x, y, size, color = ink, options = {}) {
  const { face = sans, align = 'left', spacing = 0, italic = false } = options;
  ctx.font = `${italic ? 'italic ' : ''}${size}px ${face}`;
  ctx.fillStyle = color;
  ctx.textAlign = align;
  ctx.textBaseline = 'alphabetic';
  ctx.letterSpacing = `${spacing}px`;
  ctx.fillText(value, x, y);
  ctx.letterSpacing = '0px';
}

function label(ctx, value, x, y, color, align = 'left') {
  text(ctx, value, x, y, 23, color, { face: mono, spacing: 1.8, align });
}

function rect(ctx, x, y, w, h, color) {
  ctx.fillStyle = color;
  ctx.fillRect(x, y, w, h);
}

function line(ctx, x0, y0, x1, y1, color, weight = 1.6) {
  ctx.beginPath();
  ctx.moveTo(x0, y0);
  ctx.lineTo(x1, y1);
  ctx.strokeStyle = color;
  ctx.lineWidth = weight;
  ctx.stroke();
}

function dot(ctx, x, y, radius, color) {
  ctx.beginPath();
  ctx.arc(x, y, radius, 0, TAU);
  ctx.fillStyle = color;
  ctx.fill();
}

function curve(ctx, fn, progress, color, width = 3) {
  if (progress <= 0) return;
  const steps = Math.max(2, Math.ceil(150 * progress));
  ctx.beginPath();
  for (let i = 0; i <= steps; i++) {
    const [x, y] = fn(progress * i / steps);
    i === 0 ? ctx.moveTo(x, y) : ctx.lineTo(x, y);
  }
  ctx.strokeStyle = color;
  ctx.lineWidth = width;
  ctx.lineCap = 'round';
  ctx.lineJoin = 'round';
  ctx.stroke();
}

function layer(ctx, opacity, dy, draw) {
  if (opacity <= 0) return;
  ctx.save();
  ctx.globalAlpha *= opacity;
  ctx.translate(0, dy);
  draw();
  ctx.restore();
}

let grain;
function paper(ctx, color, darkPaper = false) {
  rect(ctx, 0, 0, W, H, color);
  if (!grain) {
    const tile = new OffscreenCanvas(256, 256);
    const texture = tile.getContext('2d');
    const image = texture.createImageData(256, 256);
    let seed = 707;
    for (let i = 0; i < image.data.length; i += 4) {
      seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0;
      const value = seed >>> 24;
      image.data[i] = image.data[i + 1] = image.data[i + 2] = value < 128 ? 0 : 255;
      image.data[i + 3] = Math.abs(value - 128) * 0.19;
    }
    texture.putImageData(image, 0, 0);
    grain = tile;
  }
  ctx.save();
  ctx.globalAlpha *= darkPaper ? 0.32 : 0.55;
  ctx.fillStyle = ctx.createPattern(grain, 'repeat');
  ctx.fillRect(0, 0, W, H);
  ctx.restore();
}

function heading(ctx, n, name, color, rule) {
  label(ctx, `FIELD NOTES  /  ${name}`, L, 365, color);
  label(ctx, `${n}—06`, R, 365, color, 'right');
  line(ctx, L, 388, R, 388, rule);
}

function lines(ctx, values, x, baseline, size, leading, color, spacing = -2) {
  values.forEach((value, i) => text(ctx, value, x, baseline + i * leading, size, color, { spacing }));
}

const code = [
  [['import ', '#c5b8e2'], ['numpy ', light], ['as ', '#c5b8e2'], ['np', light]],
  [['x ', light], ['= ', '#a9bfd1'], ['np.linspace(', light], ['0, 2*np.pi, 240', lime], [')', light]],
  [['def ', '#c5b8e2'], ['wave', '#b5cde2'], ['(phase):', light]],
  [['    return ', '#c5b8e2'], ['np.sin(x + phase)', light]],
];

export default {
  introduction(s) {
    const t = s.t;
    s.draw({}, (ctx) => {
      paper(ctx, cream);
      const open = ramp(t, 0.45, 1.24);
      const phrase = ramp(t, 0.92, 2.05);
      layer(ctx, ramp(t, 0.92, 1.8), 0, () => heading(ctx, '01', 'OPENING', '#4f5664', '#a9a6a0'));
      layer(ctx, open, 12 * (1 - open), () => text(ctx, 'hi.', L, 829, 104, ink, { spacing: -5 }));
      if (t < 1.28 && Math.floor(t / 0.33) % 2 === 0) {
        rect(ctx, mix(L, L + 115, open), 749, 5, 81, graphite);
      }
      layer(ctx, phrase, 16 * (1 - phrase), () => {
        lines(ctx, ['i study', 'mathematics.'], L, 946, 104, 113, ink, -5);
      });
      const note = ramp(t, 1.92, 2.72);
      layer(ctx, note, 10 * (1 - note), () => {
        line(ctx, L, 1124, L + 43, 1124, '#8291a4', 2);
        text(ctx, 'somewhere between mathematics', L, 1180, 47, graphite, { face: serif, italic: true });
        text(ctx, 'and imagination.', L, 1229, 47, graphite, { face: serif, italic: true });
        dot(ctx, R - 7, 1220, 7, '#a0aa77');
      });
    });
  },

  mathematics(s) {
    const t = s.t;
    s.draw({}, (ctx) => {
      paper(ctx, blue);
      heading(ctx, '02', 'MATHEMATICS', graphite, '#9daeb7');
      const copy = ramp(t, 0.18, 0.96);
      layer(ctx, copy, 14 * (1 - copy), () => {
        lines(ctx, ['but i like making', 'equations move.'], L, 559, 80, 86, ink, -3);
      });
      const x = MID;
      const y = 895;
      const morph = ramp(t, 1.5, 3.02);
      const graph = ramp(t, 2.32, 3.38);
      const trace = ramp(t, 0.22, 1.42);
      const wave = (u) => {
        const angle = Math.PI + TAU * u;
        return [
          x + mix(188 * Math.cos(angle), -359 + 718 * u, morph),
          y + mix(188 * Math.sin(angle), -134 * Math.sin(TAU * u), morph),
        ];
      };
      layer(ctx, graph, 0, () => {
        for (let i = 0; i <= 12; i++) {
          const gx = x - 359 + i * (718 / 12);
          line(ctx, gx, y - 180, gx, y + 180, '#bccbd1');
        }
        for (let j = -3; j <= 3; j++) {
          const gy = y + j * 60;
          line(ctx, x - 359, gy, x + 359, gy, j === 0 ? '#879fae' : '#bccbd1');
        }
        label(ctx, '0', x - 359, 1117, graphite);
        label(ctx, 'π', x, 1117, graphite, 'center');
        label(ctx, '2π', x + 359, 1117, graphite, 'right');
        line(ctx, L, 1170, R, 1170, '#a1b3bc');
        text(ctx, 'y = sin(x)', L, 1220, 34, graphite, { face: mono });
        label(ctx, 'FIG. 01', R, 1220, graphite, 'right');
      });
      layer(ctx, 0.35 * (1 - graph), 0, () => {
        line(ctx, x - 220, y, x + 220, y, '#7c94a2');
        line(ctx, x, y - 220, x, y + 220, '#7c94a2');
      });
      curve(ctx, wave, trace, '#495f79', 4.2);
      if (trace > 0) {
        const u = mix(trace, 0.68, ramp(t, 3.1, 4.62));
        const [dx, dy] = wave(u);
        if (graph > 0) {
          layer(ctx, graph, 0, () => line(ctx, dx, dy, dx, y, '#8499a6', 2));
        }
        dot(ctx, dx, dy, 9, '#586f86');
        dot(ctx, dx, dy, 4.5, lime);
      }
    });
  },

  coding(s) {
    const t = s.t;
    s.draw({}, (ctx) => {
      paper(ctx, dark, true);
      heading(ctx, '03', 'CREATIVE CODING', '#b7c4d3', '#586376');
      const copy = ramp(t, 0.15, 0.87);
      layer(ctx, copy, 12 * (1 - copy), () => {
        lines(ctx, ['some ideas', 'become code.'], L, 540, 86, 90, light, -3);
      });

      rect(ctx, L, 687, R - L, 279, '#252d3c');
      rect(ctx, L, 687, R - L, 57, '#303a4a');
      dot(ctx, L + 25, 715, 5, lime);
      label(ctx, 'wave.py', L + 47, 723, '#e0dfea');
      label(ctx, 'PYTHON', R - 21, 723, '#b9c7d7', 'right');
      code.forEach((parts, i) => {
        const start = 0.37 + 0.31 * i;
        const y = 793 + i * 47;
        const reveal = clamp((t - start) / 0.36);
        if (reveal <= 0) return;
        text(ctx, String(i + 1).padStart(2, '0'), L + 22, y, 24, '#a0afc2', { face: mono });
        ctx.save();
        ctx.beginPath();
        ctx.rect(L + 81, y - 32, 653 * reveal, 45);
        ctx.clip();
        let x = L + 81;
        for (const [chunk, color] of parts) {
          text(ctx, chunk, x, y, 31, color, { face: mono });
          x += ctx.measureText(chunk).width;
        }
        ctx.restore();
      });

      const plot = ramp(t, 1.65, 2.4);
      layer(ctx, plot, 12 * (1 - plot), () => {
        const y = 1151;
        line(ctx, L, 1006, R, 1006, '#546073');
        label(ctx, 'OUTPUT  /  PHASE STUDY', L, 1047, '#a9bad0');
        line(ctx, L + 14, y, R - 14, y, '#57667b');
        const phase = 0.9 * Math.max(0, t - 1.8);
        const graph = (u, offset = 0) => [
          mix(L + 14, R - 14, u),
          y - 73 * Math.sin(TAU * u + phase + offset),
        ];
        for (const offset of [0.31, 0.67, 1.05]) {
          curve(ctx, (u) => graph(u, offset), plot, '#4a596f', 1.8);
        }
        curve(ctx, graph, plot, '#bfcbe3', 3.4);
        const [dx, dy] = graph(Math.min(plot, 0.59));
        line(ctx, dx, y, dx, dy, '#718498', 1.4);
        dot(ctx, dx, dy, 7, lime);
      });
    });
  },

  projects(s) {
    const t = s.t;
    s.draw({}, (ctx) => {
      paper(ctx, lavender);
      heading(ctx, '04', 'PROJECTS', '#55536a', '#aaa3b5');
      const copy = ramp(t, 0.18, 0.87);
      layer(ctx, copy, 12 * (1 - copy), () => {
        lines(ctx, ['some become', 'little projects.'], L, 536, 83, 87, ink, -3);
      });
    });

    const cards = [
      { name: 'Manim Studio', note: 'MATHEMATICAL ANIMATION', bg: '#f2eee5', art: '#101b25' },
      { name: 'PhysLab', note: 'PHYSICS', bg: '#d3dfe5', art: '#c2d2dc' },
      { name: 'AI experiments', note: 'CREATIVE COMPUTING', bg: '#eeeaf0', art: '#d8d1e3' },
    ];
    const top = 675;
    const stride = 189;
    const height = 172;
    const artWidth = 300;
    cards.forEach(({ name, note, bg, art }, i) => {
      const y = top + stride * i;
      const at = 0.72 + i * 0.45;
      const p = ramp(t, at, at + 0.68);
      const dy = 16 * (1 - p);
      s.draw({}, (ctx) => layer(ctx, p, dy, () => {
        rect(ctx, L, y, R - L, height, bg);
        rect(ctx, R - artWidth, y, artWidth, height, art);
        label(ctx, `0${i + 1}`, L + 24, y + 34, '#57586b');
        text(ctx, name, L + 24, y + 93, 52, ink, { spacing: -1.8 });
        label(ctx, note, L + 24, y + 136, '#53596a');
        if (i === 1) {
          const x = R - artWidth + 35;
          const base = y + 137;
          const flight = (u) => [x + 227 * u, base - 337 * u * (1 - u)];
          line(ctx, x - 6, base, x + 236, base, '#6d879c');
          line(ctx, x, base + 6, x, y + 43, '#6d879c');
          curve(ctx, flight, 1, '#4a6380', 2.7);
          const [px, py] = flight(mix(0.15, 0.87, ramp(t, at + 0.3, 4.8)));
          line(ctx, px, py, px, base, '#8094a6');
          dot(ctx, px, py, 7, '#697849');
        }
        if (i === 2) {
          const cx = R - artWidth / 2;
          const cy = y + height / 2;
          const offsets = [-0.65, -0.18, 0.34, 0.78];
          offsets.forEach((angle, j) => {
            ctx.save();
            ctx.translate(cx, cy);
            ctx.rotate(angle + t * 0.045);
            ctx.beginPath();
            ctx.ellipse(0, 0, 92 - j * 7, 38 + j * 3, 0, 0, TAU);
            ctx.strokeStyle = '#716986';
            ctx.lineWidth = 1.5;
            ctx.stroke();
            ctx.restore();
          });
          dot(ctx, cx, cy, 6, '#687449');
        }
      }));
      if (i === 0) {
        s.image('assets/manim-parabola.png', {
          x: R - artWidth / 2, y: y + height / 2 + dy,
          w: artWidth, h: height, fit: 'cover', radius: 0,
          enter: 'none', opacity: p, at, shadow: false, camera: false,
        });
      }
    });
  },

  process(s) {
    const t = s.t;
    const terminal = ramp(t, 0.27, 0.72) * (1 - ramp(t, 1.61, 2.12));
    const output = ramp(t, 1.91, 2.62);
    s.draw({}, (ctx) => {
      paper(ctx, slate, true);
      heading(ctx, '05', 'PROCESS', '#bac8d8', '#68798d');
      const copy = ramp(t, 0.16, 0.82);
      layer(ctx, copy, 12 * (1 - copy), () => {
        lines(ctx, ['sometimes they work.', "sometimes they don't."], L, 546, 65, 77, light);
      });

      layer(ctx, terminal, -12 * (1 - terminal), () => {
        rect(ctx, L, 814, R - L, 303, '#171e29');
        line(ctx, L, 879, R, 879, '#556579');
        label(ctx, 'TERMINAL', L + 27, 857, '#adbed1');
        text(ctx, '$ manim study.py Study', L + 27, 946, 32, light, { face: mono });
        layer(ctx, ramp(t, 0.68, 1.05), 0, () => {
          text(ctx, "NameError: name 'axes' is not defined", L + 27, 1007, 27, '#e1aca6', { face: mono });
        });
      });
      layer(ctx, output, 0, () => {
        line(ctx, L, 663, R, 663, '#68798d');
        label(ctx, 'RENDER  /  PARABOLA STUDY', L, 712, '#c9d2de');
        line(ctx, L, 1191, R, 1191, '#68798d');
        dot(ctx, L + 7, 1228, 6, lime);
        label(ctx, 'PREVIEW READY', L + 28, 1236, '#c9d2de');
      });
    });
    s.clip('assets/manim-parabola.mp4', {
      at: 2.16, x: MID, y: 954, w: 778, h: 438, speed: 0.54,
      enter: 'fade', dur: 0.47, radius: 0, shadow: false, camera: false,
    });
  },

  closing(s) {
    const t = s.t;
    s.draw({}, (ctx) => {
      paper(ctx, cream);
      const signature = ramp(t, 2.67, 3.52);
      const copy = ramp(t, 0.18, 1.08) * (1 - ramp(t, 2.65, 3.30));
      const header = 1 - ramp(t, 2.72, 3.54);
      layer(ctx, header, 0, () => heading(ctx, '06', 'TO BE CONTINUED', '#545a66', '#a9a6a0'));
      layer(ctx, copy, 14 * (1 - copy), () => {
        lines(ctx, ["so i thought i'd", 'share the process.'], L, 560, 79, 85, ink, -3);
      });

      const fold = ramp(t, 0.72, 2.77);
      const sketch = (u) => [
        MID + (u - 0.5) * mix(650, 126, fold),
        mix(953, 876, fold) - mix(126, 7, fold) * Math.sin(TAU * u + t * 0.24),
      ];
      layer(ctx, 1 - fold, 0, () => {
        line(ctx, MID - 325, 953, MID + 325, 953, '#b0b6bc');
        curve(ctx, sketch, 1, graphite, 3);
        const [x, y] = sketch(0.67);
        dot(ctx, x, y, 8, '#879568');
      });
      layer(ctx, ramp(t, 1.74, 2.88), 0, () => {
        const gap = mix(83, 47, fold);
        dot(ctx, MID - gap, 876, 9, '#71869b');
        ctx.save();
        ctx.translate(MID, 876);
        ctx.rotate(Math.PI / 4);
        rect(ctx, -7, -7, 14, 14, '#a399b5');
        ctx.restore();
        dot(ctx, MID + gap, 876, 6, '#899565');
      });
      layer(ctx, signature, 10 * (1 - signature), () => {
        text(ctx, '@kyodoescoding', MID, 1001, 70, ink, { align: 'center', spacing: -2.6 });
        line(ctx, MID - 38, 1053, MID + 38, 1053, '#adb69c', 2);
      });
    });
  },
};
