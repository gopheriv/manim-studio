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
  [key: string]: unknown;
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

export type ProjectDocument = {
  schemaVersion: '1.0.0';
  id: string;
  name: string;
  graph: ProjectGraph;
  timeline: TimelineEvent[];
  scene: SceneConfig;
  scenes?: SceneDocument[];
  activeSceneId?: string | null;
  assets?: ProjectAsset[];
  sourceVersion?: string;
  createdAt: string;
  updatedAt: string;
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
  createdAt: string;
  updatedAt: string;
};

export type SavedGraphComponentSummary = Omit<SavedGraphComponent, 'graph' | 'timeline'>;

export type ValidationIssue = {
  code: string;
  message: string;
  nodeId?: string | null;
  edgeId?: string | null;
};

export type RenderJob = {
  id: string;
  status: 'queued' | 'running' | 'succeeded' | 'failed' | 'cancelled';
  createdAt: string;
  updatedAt: string;
  projectId?: string | null;
  sceneId?: string | null;
  revision?: string | null;
  sceneName?: string | null;
  message?: string | null;
  artifactUrl?: string | null;
  logsUrl?: string | null;
};

export type SearchResult = {
  score: number;
  component: ComponentDefinition;
  matchedTerms: string[];
  evidence: RetrievalEvidence[];
  retrievalMode: 'bm25' | 'hybrid';
};

export type RetrievalEvidence = {
  recordId: string;
  kind: string;
  title: string;
  sourceTitle: string;
  sourceUrl: string;
  sourceVersion: string;
  retrievedAt: string | null;
  supportedManimVersions: string[];
  score: number;
  excerpt: string;
};

export type NodeExplanation = {
  componentId: string;
  explanation: string;
  parameterNotes: Array<{ parameter: string; note: string }>;
  caveats: string[];
  evidence: RetrievalEvidence[];
};

export type GeneratedGraphResponse = {
  graph: ProjectDocument['graph'];
  timeline: TimelineEvent[];
  summary: string;
  retrievedComponents: SearchResult[];
};

export type GraphRepairResponse = {
  graph: ProjectDocument['graph'];
  timeline: TimelineEvent[];
  summary: string;
};

export type GraphPatchOperation =
  | { op: 'add_node'; node: ProjectGraph['nodes'][number] }
  | { op: 'remove_node'; node_id: string }
  | { op: 'update_parameters'; node_id: string; parameters: Record<string, unknown> }
  | { op: 'connect'; edge: ProjectGraph['edges'][number]; index: number }
  | { op: 'disconnect'; edge_id: string }
  | { op: 'add_event' | 'update_timing'; event: TimelineEvent }
  | { op: 'remove_event'; event_id: string }
  | { op: 'update_scene_settings'; scene: SceneConfig };

export type GraphPatch = {
  schema_version: 'm2m.patch.v1';
  base_revision: string;
  project_id: string | null;
  scene_id: string | null;
  operations: GraphPatchOperation[];
  evidence_ids: string[];
  reason: string;
};

export type GraphPatchResult = { graph: ProjectGraph; timeline: TimelineEvent[]; scene: SceneConfig; ir_digest: string };
export type GraphProposalReview = GraphPatchResult & { patch: GraphPatch; retrievedComponents: SearchResult[] };
export type ScenePatchRevision = {
  id: string; parent_id: string | null; base_revision: string; ir_digest: string;
  applied_at: string; patch: GraphPatch; scene: SceneDocument;
};
export type CommittedScenePatch = GraphPatchResult & { project: ProjectDocument; revision: ScenePatchRevision };
