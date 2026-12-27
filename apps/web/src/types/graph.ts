import type { Edge, Node } from '@xyflow/react';

export type PortDefinition = {
  id: string;
  label: string;
  type: string;
  required: boolean;
  multiple: boolean;
  capabilities?: string[];
  requiresCapabilities?: string[];
};

export type ParameterDefinition = {
  type: string;
  default: unknown;
  min?: number;
  max?: number;
  max_length?: number;
  options?: string[];
  [key: string]: unknown;
};

export type VisibleWhen = { parameter: string; equals: unknown[] } | { inputConnected: string; is: boolean };

/** How the editor shows one parameter. Served by the API; never part of the parameter schema. */
export type ParameterPresentation = {
  label: string;
  help: string;
  group: string;
  widget: string;
  unit?: string;
  step?: number;
  optionLabels?: Record<string, string>;
  variables?: string[];
  axisLabels?: string[];
  columnLabels?: string[];
  visibleWhen?: VisibleWhen;
};

export type PortPresentation = { typeLabel: string; accepts?: string; help?: string };

export type BlockPresentation = {
  icon: string;
  summary: string[];
  /** Everyday words that find the block. */
  searchWords?: string[];
  groups: string[];
  parameters: Record<string, ParameterPresentation>;
  ports: { inputs: Record<string, PortPresentation>; outputs: Record<string, PortPresentation> };
};

/** What a block needs from the renderer; the API works it out from the block. */
export type BlockCapabilities = {
  dimension: '2d' | '3d' | 'both';
  requiresTex: boolean;
  /** False when only Cairo can draw it. */
  opengl: boolean;
  /** How Fast geometry shows it: as Manim draws it, roughly, or not at all. */
  previewSupport?: 'exact' | 'approximate' | 'native';
  /** It has handles on the stage. */
  stageEditable?: boolean;
  /** Whether it can go anywhere, belongs to another block, or gets its place from the 3D scene. */
  placement?: 'free' | 'anchored' | 'fixed';
  costHint?: 'fast' | 'moderate' | 'heavy';
  /** Parameters that can follow other blocks: a name, or `start[1]` for one coordinate of a point. */
  bindable?: string[];
};

export type ComponentDefinition = {
  id: string;
  version: string;
  name: string;
  category: string;
  subcategory?: string;
  description: string;
  engine: string;
  kind: string;
  executionBehavior?: 'object' | 'animation' | 'control' | 'scene';
  parameters: Record<string, ParameterDefinition>;
  inputs: PortDefinition[];
  outputs: PortDefinition[];
  tags: string[];
  manimSymbols?: string[];
  supportedManimVersions?: string[];
  documentationRefs?: string[];
  presentation?: BlockPresentation;
  capabilities?: BlockCapabilities;
};

export type StudioNodeData = {
  componentId: string;
  name: string;
  category: string;
  description: string;
  kind: string;
  executionBehavior?: string;
  parameters: Record<string, unknown>;
  inputs: PortDefinition[];
  outputs: PortDefinition[];
  proposalChange?: 'added' | 'modified' | 'removed';
  /** Left out of the video for now, or the only thing in it. */
  bypass?: 'mute' | 'solo';
  /** Where the author put the block, on top of its own parameters. */
  placement?: Placement2D;
  /** Parameters that follow other blocks while the scene runs, by parameter name. */
  bindings?: Record<string, ParameterBinding>;
  [key: string]: unknown;
};

export type Placement2D = {
  position?: [number, number] | null;
  /** In degrees, against the clock. */
  rotation?: number;
  scale?: number;
  pivot?: 'center' | 'left' | 'right' | 'top' | 'bottom' | 'top_left' | 'top_right' | 'bottom_left' | 'bottom_right';
};

/** An expression over values of other blocks: `sources` gives each name in it a block and one of its properties. */
/** `value` belongs to a tracker, the others to a block that is drawn. */
export type BindingProperty = 'value' | 'x' | 'y' | 'left' | 'right' | 'bottom' | 'top' | 'width' | 'height';

export type ParameterBinding = {
  expression: string;
  sources: Record<string, { nodeId: string; property: BindingProperty }>;
  /** For a colour: the expression mixes these two, from 0 to 1. */
  colors?: [string, string] | null;
};

export type StudioNode = Node<StudioNodeData, 'studio'>;
export type StudioEdge = Edge;

export type TimelineEvent = {
  id: string;
  nodeId: string;
  start: number;
  duration: number;
  easing?: 'linear' | 'smooth' | 'ease_in_sine' | 'ease_out_sine' | 'ease_in_out_sine';
};

export type AudioClipKind = 'voiceover' | 'music' | 'sfx';

export type AudioClip = {
  id: string;
  label: string;
  kind: AudioClipKind;
  assetId: string;
  start: number;
  trimStart: number;
  duration: number;
  volume: number;
  fadeIn: number;
  fadeOut: number;
  muted: boolean;
  captionText?: string | null;
};

/** A named group of blocks, shown as a frame in the graph and as a strip over the timeline. */
export type MacroPort = { nodeId: string; handle: string; label: string };
/** What a reusable block shows of the blocks inside it. `default` is the value it started with. */
export type Macro = {
  /** The saved block it was made from. */
  sourceId?: string | null;
  parameters: Array<{ nodeId: string; name: string; label: string; default?: unknown }>;
  inputs: MacroPort[];
  outputs: MacroPort[];
};
/** A named group of blocks. With `macro` it is used as one block. */
export type Chapter = { id: string; name: string; color: string; nodeIds: string[]; macro?: Macro | null };

export type SceneConfig = {
  background: string;
  quality: 'preview' | 'production';
  frameRate: number;
  frameWidth: number;
  frameHeight: number;
  pixelWidth?: number | null;
  pixelHeight?: number | null;
};

export type ProjectGraph = {
  schemaVersion: '1.0.0';
  nodes: Array<{
    id: string;
    componentId: string;
    parameters: Record<string, unknown>;
    position: { x: number; y: number };
    bypass?: 'mute' | 'solo' | null;
    placement?: Placement2D | null;
    bindings?: Record<string, ParameterBinding> | null;
  }>;
  edges: Array<{
    id: string;
    source: string;
    target: string;
    sourceHandle: string;
    targetHandle: string;
  }>;
};

export type SceneDocument = {
  id: string;
  name: string;
  graph: ProjectGraph;
  timeline: TimelineEvent[];
  audioTracks?: AudioClip[];
  chapters?: Chapter[];
  rendererConfig: SceneConfig;
  createdAt: string;
  updatedAt: string;
};

export type ProjectAsset = {
  id: string;
  name: string;
  mediaType: string;
  location: string;
  sizeBytes?: number | null;
};

export type ProjectSummary = { id: string; name: string; updatedAt: string; sceneCount: number };

export type ProjectDocument = {
  schemaVersion: '1.0.0';
  id: string;
  name: string;
  graph: ProjectGraph;
  timeline: TimelineEvent[];
  audioTracks?: AudioClip[];
  chapters?: Chapter[];
  scene: SceneConfig;
  scenes?: SceneDocument[];
  activeSceneId?: string | null;
  assets?: ProjectAsset[];
  sourceVersion?: string;
  createdAt: string;
  updatedAt: string;
  /** When the server stored the version this one is based on. Only known here, not sent as part of the project. */
  savedAt?: string;
};

export type SavedGraphComponent = {
  id: string;
  schemaVersion: '1.0.0';
  name: string;
  description: string;
  tags: string[];
  componentIds: string[];
  graph: ProjectGraph;
  timeline: TimelineEvent[];
  /** Set when the graph is used as one block. */
  macro?: Macro | null;
  createdAt: string;
  updatedAt: string;
};

export type SavedGraphComponentSummary = Omit<SavedGraphComponent, 'graph' | 'timeline'>;

/** What the renderer needs for a scene, and which blocks need it. */
export type SceneRequirements = {
  needs3d: boolean;
  needsMovingCamera: boolean;
  needsTex: boolean;
  texNodeIds: string[];
  unsupportedOpenglNodeIds: string[];
};

export type ValidationIssue = {
  code: string;
  message: string;
  nodeId?: string | null;
  edgeId?: string | null;
  portId?: string | null;
  projectId?: string | null;
  sceneId?: string | null;
  eventId?: string | null;
  relatedEventId?: string | null;
  targetId?: string | null;
  property?: string | null;
  start?: number | null;
  end?: number | null;
  resolution?: string | null;
  sourceLine?: number | null;
  operation?: string | null;
  parameters?: string[];
};

export type SourceMapEntry = {
  startLine: number;
  endLine: number;
  nodeId: string;
  projectId?: string | null;
  sceneId?: string | null;
  eventId?: string | null;
  operation: string;
  parameters: string[];
};

export type MathFinding = {
  status: 'verified' | 'disproved' | 'unknown' | 'unsupported' | 'error';
  property: string;
  expression: string;
  expected: string;
  method: string;
  assumptions: string[];
  message: string;
  counterexample?: string | null;
  nodeId?: string | null;
  sourceNodeId?: string | null;
  override: boolean;
};

/** How faithfully Fast geometry reproduces one object: exactly, approximately, frozen at its last known state, or not at all. */
export type EvaluatedObjectFidelity = 'exact' | 'approximate' | 'frozen' | 'unavailable';

export type EvaluatedObject = {
  nodeId: string;
  paths: Array<Array<[number, number]>>;
  closed: boolean;
  position: [number, number];
  /** Row-major affine `[a, b, c, d, tx, ty]`: world = (a·x + b·y + tx, c·x + d·y + ty) from block parameter space. */
  transform: [number, number, number, number, number, number];
  bounds: [number, number, number, number];
  color: string;
  fillOpacity: number;
  strokeOpacity: number;
  visible: boolean;
  framePlacement: 'hidden' | 'inside' | 'crossing' | 'outside';
  /** Absent from older servers, which only return exactly evaluated objects. */
  fidelity?: EvaluatedObjectFidelity;
  /** The lines of a 3D model, without its faces. */
  wire?: boolean;
  /** What the parameters that follow an expression are at this moment. */
  bound?: Record<string, number | string>;
  /** For a block that can be placed: the point its placement holds, before any animation and at this time. */
  pivot?: [number, number];
  pivotNow?: [number, number];
};

export type EvaluatedScene = {
  mode: 'approximate';
  supported: boolean;
  /** True when some blocks need a Manim frame but the remaining objects are still drawn. */
  partial?: boolean;
  time: number;
  duration: number;
  irDigest: string;
  frameWidth: number;
  frameHeight: number;
  background: string;
  objects: EvaluatedObject[];
  warnings: Array<{ nodeId: string; operation: string; category: 'stateful' | 'unsupported'; message: string }>;
};
