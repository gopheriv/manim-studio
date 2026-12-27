import { api } from '../api';
import { blobToBase64 } from '../portableAssets';
import type { ProjectDocument } from '../types';
import { fileSlug, type PendingProjectAsset, type PortableProjectFile } from './projectDocuments';
import { parsePortableProjectInput } from './projectValidation';

function triggerDownload(blob: Blob, filename: string) {
  const link = URL.createObjectURL(blob);
  const anchor = document.createElement('a');
  anchor.href = link;
  anchor.download = filename;
  anchor.click();
  URL.revokeObjectURL(link);
}

export async function exportPortableProject(
  projectDocument: ProjectDocument,
  currentProjectId: string | undefined,
  pendingImportAssets: PendingProjectAsset[],
): Promise<number> {
  const embeddedAssets: PortableProjectFile['embeddedAssets'] = pendingImportAssets.map(
    ({ name, mediaType, dataBase64 }) => ({ name, mediaType, dataBase64 }),
  );
  if (currentProjectId) {
    const savedAssets = await api.assets(currentProjectId);
    projectDocument.assets = savedAssets;
    for (const asset of savedAssets) {
      const blob = await api.downloadAsset(currentProjectId, asset.id);
      embeddedAssets.push({ name: asset.name, mediaType: asset.mediaType, dataBase64: await blobToBase64(blob) });
    }
  }
  const portable: PortableProjectFile = {
    format: 'manim-studio-project',
    formatVersion: 1,
    project: { ...projectDocument, savedAt: undefined },
    embeddedAssets,
  };
  triggerDownload(
    new Blob([JSON.stringify(portable, null, 2)], { type: 'application/json' }),
    `${fileSlug(projectDocument.name)}.json`,
  );
  return embeddedAssets.length;
}

export function exportCompiledPython(compiledCode: string, projectName: string) {
  const filename = fileSlug(projectName);
  triggerDownload(new Blob([compiledCode], { type: 'text/x-python' }), `${filename}.py`);
}

export type ImportedProjectBundle = {
  imported: ProjectDocument;
  stagedAssets: PendingProjectAsset[];
  hadUnembeddedAssets: boolean;
};

export async function prepareImportedProject(file: File): Promise<ImportedProjectBundle> {
  const { project: imported, embeddedAssets } = parsePortableProjectInput(await file.text(), file.name);
  const stagedAssets: PendingProjectAsset[] = embeddedAssets.map((asset) => ({
    ...asset,
    localId: crypto.randomUUID(),
  }));
  const hadUnembeddedAssets = !embeddedAssets.length && Boolean(imported.assets?.length);
  const now = new Date().toISOString();
  const normalized: ProjectDocument = {
    ...imported,
    id: crypto.randomUUID(),
    assets: [],
    createdAt: now,
    updatedAt: now,
  };
  return { imported: normalized, stagedAssets, hadUnembeddedAssets };
}
