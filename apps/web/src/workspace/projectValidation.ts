import { isBase64, type EmbeddedProjectAsset } from '../portableAssets';
import type { AudioClip, BrowserSession, ProjectDocument, ProjectGraph, SceneConfig, TimelineEvent } from '../types';
import type { WorkspaceDraft } from '../drafts';

export function isRecord(value: unknown): value is Record<string, unknown> {
  return Boolean(value) && typeof value === 'object' && !Array.isArray(value);
}

export function isFiniteNumber(value: unknown): value is number {
  return typeof value === 'number' && Number.isFinite(value);
}

/**
 * Validates a full or partial SceneConfig object.
 * Missing fields are permitted because `loadProject` merges defaults (`{ ...defaultScene, ...scene }`),
 * while any field that is present must have the expected type/enum.
 */
export function isValidSceneConfig(value: unknown): value is Partial<SceneConfig> {
  if (!isRecord(value)) return false;
  if (value.background !== undefined && typeof value.background !== 'string') return false;
  if (value.quality !== undefined && value.quality !== 'preview' && value.quality !== 'production') return false;
  if (value.frameRate !== undefined && !isFiniteNumber(value.frameRate)) return false;
  if (value.frameWidth !== undefined && !isFiniteNumber(value.frameWidth)) return false;
  if (value.frameHeight !== undefined && !isFiniteNumber(value.frameHeight)) return false;
  if (value.pixelWidth !== undefined && value.pixelWidth !== null && !isFiniteNumber(value.pixelWidth)) return false;
  if (value.pixelHeight !== undefined && value.pixelHeight !== null && !isFiniteNumber(value.pixelHeight)) return false;
  return true;
}

export function isValidProjectGraph(value: unknown): value is ProjectGraph {
  if (!isRecord(value) || !Array.isArray(value.nodes)) return false;
  if (value.schemaVersion !== undefined && value.schemaVersion !== '1.0.0') return false;
  const nodesValid = value.nodes.every((node) => (
    isRecord(node)
    && typeof node.id === 'string'
    && typeof node.componentId === 'string'
    && (node.parameters === undefined || isRecord(node.parameters))
    && (node.position === undefined || (isRecord(node.position) && isFiniteNumber(node.position.x) && isFiniteNumber(node.position.y)))
  ));
  if (!nodesValid) return false;
  if (value.edges !== undefined) {
    if (!Array.isArray(value.edges)) return false;
    const edgesValid = value.edges.every((edge) => (
      isRecord(edge)
      && typeof edge.id === 'string'
      && typeof edge.source === 'string'
      && typeof edge.target === 'string'
    ));
    if (!edgesValid) return false;
  }
  return true;
}

export function isValidTimelineEvent(value: unknown): value is TimelineEvent {
  if (!isRecord(value)) return false;
  return (
    typeof value.id === 'string'
    && typeof value.nodeId === 'string'
    && isFiniteNumber(value.start)
    && isFiniteNumber(value.duration)
  );
}

export function isValidAudioClip(value: unknown): value is AudioClip {
  if (!isRecord(value)) return false;
  if (typeof value.id !== 'string' || typeof value.label !== 'string' || typeof value.assetId !== 'string') return false;
  if (value.kind !== 'voiceover' && value.kind !== 'music' && value.kind !== 'sfx') return false;
  if (!isFiniteNumber(value.start) || value.start < 0) return false;
  if (!isFiniteNumber(value.trimStart) || value.trimStart < 0) return false;
  if (!isFiniteNumber(value.duration) || value.duration <= 0) return false;
  if (!isFiniteNumber(value.volume) || value.volume < 0) return false;
  if (!isFiniteNumber(value.fadeIn) || value.fadeIn < 0) return false;
  if (!isFiniteNumber(value.fadeOut) || value.fadeOut < 0) return false;
  if (typeof value.muted !== 'boolean') return false;
  if (value.captionText !== undefined && value.captionText !== null && typeof value.captionText !== 'string') return false;
  return true;
}

export function isValidProjectDocument(value: unknown): value is ProjectDocument {
  if (!isRecord(value)) return false;
  if (value.schemaVersion !== '1.0.0') return false;
  if (!isValidProjectGraph(value.graph)) return false;
  if (!isValidSceneConfig(value.scene)) return false;
  if (value.timeline !== undefined && (!Array.isArray(value.timeline) || !value.timeline.every(isValidTimelineEvent))) {
    return false;
  }
  if (value.audioTracks !== undefined && (!Array.isArray(value.audioTracks) || !value.audioTracks.every(isValidAudioClip))) {
    return false;
  }
  return true;
}

export function isValidEmbeddedAsset(value: unknown): value is EmbeddedProjectAsset {
  return (
    isRecord(value)
    && typeof value.name === 'string'
    && typeof value.mediaType === 'string'
    && typeof value.dataBase64 === 'string'
    && isBase64(value.dataBase64)
  );
}

export type ParsedPortableProject = {
  project: ProjectDocument;
  embeddedAssets: EmbeddedProjectAsset[];
};

/**
 * Validates and unwraps a raw JSON string uploaded via Import Project.
 * Accepts either a v1 `manim-studio-project` portable bundle or a bare `1.0.0` ProjectDocument.
 */
export function parsePortableProjectInput(rawText: string, fileName: string): ParsedPortableProject {
  let parsed: unknown;
  try {
    parsed = JSON.parse(rawText);
  } catch {
    throw new Error(`${fileName} is not valid JSON, so it cannot be imported as a project.`);
  }
  if (!isRecord(parsed)) {
    throw new Error('This file is not a supported Manim Studio 1.0.0 project.');
  }

  let candidateProject: unknown;
  let candidateAssets: unknown[] = [];

  if ('format' in parsed) {
    if (parsed.format !== 'manim-studio-project' || parsed.formatVersion !== 1 || !Array.isArray(parsed.embeddedAssets)) {
      throw new Error('This portable project format is not supported.');
    }
    candidateProject = parsed.project;
    candidateAssets = parsed.embeddedAssets;
  } else {
    candidateProject = parsed;
  }

  if (!isValidProjectDocument(candidateProject)) {
    throw new Error('This file is not a supported Manim Studio 1.0.0 project.');
  }

  const embeddedAssets: EmbeddedProjectAsset[] = candidateAssets.map((asset) => {
    if (!isValidEmbeddedAsset(asset)) {
      throw new Error('The project contains an invalid embedded asset.');
    }
    return { name: asset.name, mediaType: asset.mediaType, dataBase64: asset.dataBase64 };
  });

  return { project: candidateProject, embeddedAssets };
}

export function isValidWorkspaceDraft(value: unknown, expectedKey: string): value is WorkspaceDraft {
  if (!isRecord(value)) return false;
  if (value.key !== expectedKey) return false;
  if (typeof value.projectName !== 'string' || typeof value.dirty !== 'boolean' || typeof value.updatedAt !== 'string') {
    return false;
  }
  if (value.projectId !== null && typeof value.projectId !== 'string') return false;
  return isRecord(value.project) && isValidProjectGraph(value.project.graph) && isValidSceneConfig(value.project.scene);
}

export function isValidBrowserSession(value: unknown): value is BrowserSession {
  if (!isRecord(value) || typeof value.hosted !== 'boolean') return false;
  if (value.csrfToken !== null && typeof value.csrfToken !== 'string') return false;
  if (value.account !== null) {
    if (!isRecord(value.account) || typeof value.account.id !== 'string' || typeof value.account.username !== 'string') {
      return false;
    }
  }
  return true;
}
