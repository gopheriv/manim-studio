import { useRef } from 'react';
import { FilePlus2, LoaderCircle, X } from 'lucide-react';
import { api } from '../../api';
import type { ProjectAsset } from '../../types';

export function formatBytes(value: number): string {
  if (value < 1024) return `${value} B`;
  if (value < 1024 * 1024) return `${(value / 1024).toFixed(1)} KB`;
  if (value < 1024 * 1024 * 1024) return `${(value / (1024 * 1024)).toFixed(1)} MB`;
  return `${(value / (1024 * 1024 * 1024)).toFixed(2)} GB`;
}

export function AssetsPanel({
  projectId,
  assets,
  uploading,
  onUpload,
  onDelete,
}: {
  projectId: string | null;
  assets: ProjectAsset[];
  uploading: boolean;
  onUpload: (file: File) => void;
  onDelete: (assetId: string) => void;
}) {
  const inputRef = useRef<HTMLInputElement>(null);

  return (
    <div className="assets-panel">
      <div className="assets-heading">
        <div>
          <strong>Project assets</strong>
          <span>Files are stored with the project and can be downloaded or removed.</span>
        </div>
        <button
          className="button button-outline compact"
          onClick={() => inputRef.current?.click()}
          disabled={!projectId || uploading}
        >
          {uploading ? <LoaderCircle className="spin" size={14} /> : <FilePlus2 size={14} />}
          {uploading ? 'Uploading' : 'Upload asset'}
        </button>
        <input
          ref={inputRef}
          type="file"
          hidden
          onChange={(event) => {
            const file = event.target.files?.[0];
            if (file) onUpload(file);
            event.target.value = '';
          }}
        />
      </div>

      {!projectId ? (
        <div className="assets-empty">Save this project to add assets.</div>
      ) : assets.length === 0 ? (
        <div className="assets-empty">No assets yet. Upload an image, audio file, or other project resource.</div>
      ) : (
        <div className="asset-list">
          {assets.map((asset) => (
            <div className="asset-row" key={asset.id}>
              <a href={api.assetUrl(projectId, asset.id)} download={asset.name}>
                <FilePlus2 size={15} />
                <span>
                  <strong>{asset.name}</strong>
                  <small>{asset.mediaType} · {formatBytes(asset.sizeBytes ?? 0)}</small>
                </span>
              </a>
              <button
                className="icon-button"
                aria-label={`Delete ${asset.name}`}
                title="Delete asset"
                onClick={() => onDelete(asset.id)}
              >
                <X size={14} />
              </button>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
