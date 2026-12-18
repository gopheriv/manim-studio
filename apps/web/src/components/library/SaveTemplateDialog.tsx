import { useRef, useState, type FormEvent } from 'react';
import { LoaderCircle, Save } from 'lucide-react';
import { useModalFocus } from '../../modalFocus';
import type { SaveTemplatePayload } from '../../hooks/useWorkspaceLifecycle';

export function SaveTemplateDialog({
  open,
  defaultProjectName,
  saving,
  onClose,
  onSave,
}: {
  open: boolean;
  defaultProjectName: string;
  saving: boolean;
  onClose: () => void;
  onSave: (payload: SaveTemplatePayload) => Promise<boolean>;
}) {
  if (!open) return null;
  return (
    <SaveTemplateDialogContent
      defaultProjectName={defaultProjectName}
      saving={saving}
      onClose={onClose}
      onSave={onSave}
    />
  );
}

function SaveTemplateDialogContent({
  defaultProjectName,
  saving,
  onClose,
  onSave,
}: {
  defaultProjectName: string;
  saving: boolean;
  onClose: () => void;
  onSave: (payload: SaveTemplatePayload) => Promise<boolean>;
}) {
  const [name, setName] = useState(`${defaultProjectName} graph`);
  const [description, setDescription] = useState(`Reusable graph saved from ${defaultProjectName}.`);
  const [tags, setTags] = useState('');
  const dialogRef = useRef<HTMLFormElement>(null);
  useModalFocus(true, dialogRef, onClose, !saving);

  const handleSubmit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    void onSave({ name, description, tags });
  };

  return (
    <div
      className="dialog-backdrop"
      onMouseDown={(event) => {
        if (event.target === event.currentTarget && !saving) onClose();
      }}
    >
      <form
        ref={dialogRef}
        className="saved-graph-dialog"
        role="dialog"
        aria-modal="true"
        aria-labelledby="saved-graph-dialog-title"
        onSubmit={handleSubmit}
      >
        <div className="dialog-eyebrow">REUSABLE COMPONENT</div>
        <h2 id="saved-graph-dialog-title">Save graph to your library</h2>
        <p>Selected nodes will be saved. With no selection, the full scene graph is saved. The graph must pass Studio validation before it is stored.</p>
        <label className="dialog-field">
          <span>Name</span>
          <input data-autofocus required maxLength={120} value={name} onChange={(event) => setName(event.target.value)} />
        </label>
        <label className="dialog-field">
          <span>Description</span>
          <textarea required maxLength={500} rows={3} value={description} onChange={(event) => setDescription(event.target.value)} />
        </label>
        <label className="dialog-field">
          <span>Tags <small>comma separated</small></span>
          <input maxLength={800} value={tags} onChange={(event) => setTags(event.target.value)} placeholder="geometry, reveal, reusable" />
        </label>
        <div className="dialog-actions">
          <button className="button button-quiet compact" type="button" disabled={saving} onClick={onClose}>Cancel</button>
          <button className="button button-save compact" type="submit" disabled={saving}>
            {saving ? <LoaderCircle className="spin" size={14} /> : <Save size={14} />}
            {saving ? 'Saving' : 'Save graph'}
          </button>
        </div>
      </form>
    </div>
  );
}
