import {
  AbsoluteFill,
  Easing,
  Html5Audio,
  interpolate,
  OffthreadVideo,
  Sequence,
  staticFile,
  useCurrentFrame,
} from "remotion";
import { at, captions, duration, fps, speech } from "./cues";
import "./reel.css";

const teal = "#62d4c4";
const amber = "#ffb95d";
const originX = 440;
const originY = 1058;
const unit = 100;
const vertexY = originY - 2 * unit;

const ease = Easing.bezier(0.23, 0.72, 0.24, 1);
const move = (frame: number, from: number, to: number) =>
  interpolate(frame, [from, to], [0, 1], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
    easing: ease,
  });

const parabola = "M 220 574 Q 440 1542 660 574";
const ticks = [-1, 0, 1, 2, 3, 4, 5, 6, 7];

const Vertex = ({
  x,
  y,
  ring = 0,
}: {
  x: number;
  y: number;
  ring?: number;
}) => (
  <g>
    <circle
      cx={x}
      cy={y}
      r={24 + 21 * ring}
      stroke={amber}
      strokeWidth="3"
      fill="none"
      opacity={0.57 * (1 - ring)}
    />
    <circle cx={x} cy={y} r="27" fill={amber} opacity=".12" />
    <circle cx={x} cy={y} r="15" fill={amber} className="vertex-core" />
    <circle cx={x} cy={y} r="6" fill="#fff4e2" />
  </g>
);

const Plot = ({
  frame,
  showAnswer,
}: {
  frame: number;
  showAnswer: boolean;
}) => {
  const lift = move(frame, at("lift"), at("land"));
  const pullback = move(frame, at("pullback") - 1, at("pullback") + 12);
  const closeup = 1 + 0.22 * (1 - pullback);
  const y = originY - 2 * unit * lift;
  const chart = `translate(${originX} ${originY}) scale(${closeup}) translate(${-originX} ${-originY})`;

  return (
    <svg className="graphic" viewBox="0 0 1080 1920">
      <defs>
        <clipPath id={`plot-${showAnswer ? "answer" : "hook"}`}>
          <rect x="98" y="522" width="798" height="658" rx="22" />
        </clipPath>
      </defs>
      <rect
        x="98"
        y="522"
        width="798"
        height="658"
        rx="22"
        fill="#101720"
        stroke="#283947"
        strokeWidth="2"
      />
      <g clipPath={`url(#plot-${showAnswer ? "answer" : "hook"})`}>
        <g transform={chart}>
          <g opacity={0.15 + 0.85 * pullback}>
            {ticks.map((tick) => (
              <path
                key={tick}
                d={`M 90 ${originY - tick * unit} H 898`}
                stroke={tick === 0 ? "#677b8b" : "#243541"}
                strokeWidth={tick === 0 ? 2.5 : 1.5}
              />
            ))}
            {[-3, -2, -1, 0, 1, 2, 3, 4].map((tick) => (
              <path
                key={tick}
                d={`M ${originX + tick * unit} 480 V 1180`}
                stroke={tick === 0 ? "#677b8b" : "#243541"}
                strokeWidth={tick === 0 ? 2.5 : 1.5}
              />
            ))}
          </g>
          <path
            d={parabola}
            fill="none"
            stroke="#6f8393"
            strokeWidth="5"
            opacity={0.46 * lift}
            strokeDasharray="10 12"
          />
          <path
            d={parabola}
            transform={`translate(0 ${y - originY})`}
            fill="none"
            stroke={teal}
            strokeWidth="8"
            strokeLinecap="round"
          />
          <Vertex
            x={originX}
            y={y}
            ring={showAnswer ? move(frame, at("land"), at("graph")) : 0}
          />
        </g>
        <text x="850" y="1104" className="axis" opacity={pullback}>
          x
        </text>
        <text x="458" y="572" className="axis" opacity={pullback}>
          y
        </text>
        {showAnswer && (
          <g>
            <path
              d="M 452 1058 H 785 M 458 858 H 785"
              fill="none"
              stroke={amber}
              strokeWidth="2"
              strokeDasharray="5 9"
              opacity=".6"
            />
            <path
              d="M 758 858 H 779 V 1058 H 758 M 766 958 H 779 M 430 958 H 450"
              fill="none"
              stroke={amber}
              strokeWidth="3"
            />
            <text x="796" y="969" className="distance">
              +2
            </text>
            <circle cx={originX} cy={originY} r="8" fill="#8499ab" />
            <text x="470" y="829" className="axis">
              (0, 2)
            </text>
            <text x="460" y="1110" className="axis">
              (0, 0)
            </text>
          </g>
        )}
      </g>
    </svg>
  );
};

const ElevatorButton = ({ frame }: { frame: number }) => {
  const hit = at("punch");
  const press = move(frame, hit - 3, hit) - move(frame, hit + 2, hit + 10);
  const recede = move(frame, at("pullback"), at("lift"));

  return (
    <div className="elevator" style={{ opacity: 1 - recede }}>
      <span className="elevator-label">LIFT</span>
      <div className="button-well">
        <div
          className="button-cap"
          style={{
            transform: `translateY(${press * 8}px) scale(${1 - press * 0.1})`,
            filter: `brightness(${1 + press * 0.26})`,
            boxShadow: `0 ${8 * (1 - press)}px 0 #75471e, 0 0 ${16 + press * 26}px #ffb95d55`,
          }}
        >
          +2
        </div>
      </div>
    </div>
  );
};

const MathScene = ({ frame }: { frame: number }) => {
  const answer = frame >= at("land");

  return (
    <AbsoluteFill>
      <div className="copy">
        <div className="eyebrow">
          <i /> ALGEBRA / 01
        </div>
        <h1>
          {answer ? (
            <>
              Same shape.
              <br />
              <em>Two units up.</em>
            </>
          ) : (
            <>
              What does
              <br />
              <em className="hook-plus">+2</em> move?
            </>
          )}
        </h1>
      </div>
      <Plot frame={frame} showAnswer={answer} />
      <div className="equation">y = x²{answer && <em> + 2</em>}</div>
      {frame < at("lift") && <ElevatorButton frame={frame} />}
      <div className="caption">
        <span>{answer ? "VERTICAL TRANSLATION" : "PLOT / PARABOLA"}</span>
        <b>{answer ? "Δy = +2" : "f(x)"}</b>
      </div>
    </AbsoluteFill>
  );
};

const NodeGraph = ({ frame }: { frame: number }) => {
  const wire = move(frame, at("graph"), at("shiftX"));
  const xSelected = frame >= at("shiftX");
  const ySelected = frame >= at("shiftY");

  return (
    <AbsoluteFill>
      <div className="copy">
        <div className="eyebrow">
          <i /> MANIM STUDIO / NODE GRAPH
        </div>
        <h1>
          One Shift node.
          <br />
          <em>Two units up.</em>
        </h1>
      </div>
      <div className="node-board" />
      <svg className="graphic" viewBox="0 0 1080 1920">
        <path
          d="M 440 858 C 495 858 489 858 546 858"
          fill="none"
          stroke="#344a55"
          strokeWidth="7"
        />
        <path
          d="M 440 858 C 495 858 489 858 546 858"
          fill="none"
          stroke={teal}
          strokeWidth="7"
          pathLength="1"
          strokeDasharray={`${wire} 1`}
        />
        <rect
          x="118"
          y="741"
          width="322"
          height="192"
          rx="19"
          fill="#101d27"
          stroke="#415967"
          strokeWidth="2"
        />
        <rect
          x="546"
          y="741"
          width="318"
          height="192"
          rx="19"
          fill="#101d27"
          stroke={xSelected ? teal : "#415967"}
          strokeWidth="2"
        />
        <text x="145" y="792" className="node-label">
          GRAPHS
        </text>
        <text x="145" y="839" className="node-title">
          Function Graph
        </text>
        <text x="145" y="892" className="node-expression">
          x**2
        </text>
        <text x="574" y="792" className="node-label">
          ANIMATION
        </text>
        <text x="574" y="839" className="node-title">
          Shift
        </text>
        <text x="574" y="892" className="node-expression">
          Object
        </text>
        <Vertex x={originX} y={vertexY} ring={1} />
        <circle
          cx="546"
          cy="858"
          r="10"
          fill={xSelected ? teal : "#344a55"}
          stroke="#101d27"
          strokeWidth="3"
        />
        {wire > 0 && wire < 1 && (
          <circle
            cx={originX + (546 - originX) * wire}
            cy="858"
            r="8"
            fill={amber}
            className="vertex-core"
          />
        )}
      </svg>
      <div className="parameters">
        <span className={xSelected ? "active" : ""}>x = 0</span>
        <span className={ySelected ? "active" : ""}>y = 2</span>
      </div>
      <div className="caption">
        <span>FUNCTION GRAPH → SHIFT</span>
        <b>02 / 03</b>
      </div>
    </AbsoluteFill>
  );
};

const workflow = {
  compile: { action: "Compile", step: "01", tab: "CODE / MANIMCE PYTHON" },
  render: { action: "Render", step: "02", tab: "OUTPUT / MANIMCE" },
  preview: { action: "Scene preview", step: "03", tab: "OUTPUT / MANIMCE" },
} as const;

const WorkflowScene = ({
  stage,
  frame,
}: {
  stage: keyof typeof workflow;
  frame: number;
}) => {
  const { action, step, tab } = workflow[stage];
  const progress = move(frame, at("render"), at("preview"));

  return (
    <AbsoluteFill>
      <div className="copy">
        <div className="eyebrow">
          <i /> MANIM STUDIO / WORKFLOW
        </div>
        <h1>
          {action}
          <em>.</em>
        </h1>
      </div>
      <div className="workflow-card">
        <div className="window-bar">
          <span>
            <i />
            <i />
            <i />
          </span>
          {tab}
        </div>
        {stage === "compile" && (
          <div className="code">
            <p>
              <em>from</em> manim <em>import</em> *
            </p>
            <p>
              <b>self.play</b>(
            </p>
            <p> obj_parabola</p>
            <p> .animate.shift(</p>
            <p>
              {" "}
              RIGHT * 0.0 + <strong>UP * 2.0</strong>
            </p>
            <p> ).build()</p>
            <p> .set_run_time(1.5)</p>
            <p> .set_rate_func(</p>
            <p> rate_functions.linear</p>
            <p> )</p>
            <p>)</p>
          </div>
        )}
        {stage === "render" && (
          <div className="render-status">
            <div className="play-symbol">▶</div>
            <div>Rendering your scene</div>
            <small>MANIMCE · CAIRO</small>
            <div className="render-progress">
              <i style={{ width: `${12 + 88 * progress}%` }} />
            </div>
          </div>
        )}
        {stage === "preview" && (
          <>
            <OffthreadVideo
              className="manim-output"
              src={staticFile("manim-parabola.mp4")}
              muted
            />
            <div className="preview-status">
              <i /> RENDER COMPLETE
            </div>
          </>
        )}
      </div>
      <div className="caption">
        <span>GRAPH → PYTHON → MP4</span>
        <b>{step} / 03</b>
      </div>
    </AbsoluteFill>
  );
};

const EndCard = () => (
  <AbsoluteFill>
    <div className="copy end-copy">
      <div className="eyebrow">
        <i /> FROM EQUATION TO ANIMATION
      </div>
      <h1>
        Manim
        <br />
        <em>Studio</em>
      </h1>
      <div className="cta">
        Build your first scene <span>↗</span>
      </div>
    </div>
    <svg className="graphic end-graphic" viewBox="0 0 1080 1920">
      <path
        d="M 136 860 H 896 M 440 728 V 1160"
        stroke="#283947"
        strokeWidth="2"
        strokeDasharray="6 10"
      />
      <path
        d={parabola}
        transform="translate(0 -200)"
        fill="none"
        stroke={teal}
        strokeWidth="8"
        strokeLinecap="round"
      />
      <Vertex x={originX} y={vertexY} ring={1} />
    </svg>
    <div className="caption">
      <span>VISUAL MATH WORKSPACE</span>
      <b>y = x² + 2</b>
    </div>
  </AbsoluteFill>
);

const BlueprintChrome = () => (
  <div className="blueprint-chrome" aria-hidden="true">
    <span>
      <i /> MATH2MOTION
    </span>
    <span>FIELD NOTE 01</span>
  </div>
);

const VoiceCaption = ({ frame }: { frame: number }) => {
  const time = (frame + 0.5) / fps;
  const caption = captions.find(
    ({ start, end }) => time >= start && time < end,
  );
  return caption && <div className="voice-caption">{caption.text}</div>;
};

const musicGain = (frame: number) => {
  const time = frame / fps;
  const duck = Math.max(
    ...speech.map(({ start, end }) =>
      Math.min(
        move(time, Math.max(0.015, start - 0.2), start),
        1 - move(time, end, end + 0.36),
      ),
    ),
  );
  return 10 ** ((-14.5 - 6 * duck) / 20);
};

export const Math2MotionReel = () => {
  const frame = useCurrentFrame();
  const wipe = interpolate(frame, [at("wipe"), duration - 2], [0, 1], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
    easing: Easing.inOut(Easing.quad),
  });
  const radius = 1270 * wipe;

  return (
    <AbsoluteFill className="reel">
      <Html5Audio
        src={staticFile("addiction-slowed-excerpt.wav")}
        name="addiction (Slowed) · LONOWN & Asenssia"
        volume={musicGain}
      />
      <Html5Audio src={staticFile("english-dub.wav")} name="English dub" />
      <Sequence from={at("punch")} durationInFrames={4} name="Elevator click">
        <Html5Audio src={staticFile("elevator-click.wav")} />
      </Sequence>
      <BlueprintChrome />
      <Sequence durationInFrames={at("graph")} name="01 · +2 reveal">
        <MathScene frame={frame} />
      </Sequence>
      <Sequence
        from={at("graph")}
        durationInFrames={at("compile") - at("graph")}
        name="02 · Vertex to node"
      >
        <NodeGraph frame={frame} />
      </Sequence>
      <Sequence
        from={at("compile")}
        durationInFrames={at("render") - at("compile")}
        name="03 · Compile"
      >
        <WorkflowScene stage="compile" frame={frame} />
      </Sequence>
      <Sequence
        from={at("render")}
        durationInFrames={at("preview") - at("render")}
        name="04 · Render"
      >
        <WorkflowScene stage="render" frame={frame} />
      </Sequence>
      <Sequence
        from={at("preview")}
        durationInFrames={at("title") - at("preview")}
        name="05 · Scene preview"
      >
        <WorkflowScene stage="preview" frame={frame} />
      </Sequence>
      <Sequence
        from={at("title")}
        durationInFrames={duration - at("title")}
        name="06 · Manim Studio"
      >
        <EndCard />
      </Sequence>
      <VoiceCaption frame={frame} />
      <Sequence
        from={at("wipe")}
        durationInFrames={duration - at("wipe")}
        name="07 · Loop wipe"
        style={{ zIndex: 2 }}
      >
        <AbsoluteFill
          className="reel"
          style={{
            clipPath: `circle(${radius}px at ${originX}px ${vertexY}px)`,
          }}
        >
          <BlueprintChrome />
          <MathScene frame={0} />
        </AbsoluteFill>
        {wipe < 1 && (
          <svg className="graphic" viewBox="0 0 1080 1920">
            <circle
              cx={originX}
              cy={vertexY}
              r={Math.max(22, radius)}
              fill="none"
              stroke={teal}
              opacity=".6"
              strokeWidth="4"
            />
          </svg>
        )}
      </Sequence>
    </AbsoluteFill>
  );
};
