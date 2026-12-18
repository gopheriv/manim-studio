import { useRef, type ChangeEvent, type ReactNode } from 'react';
import {
  ArrowDownToLine,
  ArrowUpFromLine,
  ChevronDown,
  Code2,
  FilePlus2,
  FolderOpen,
  Pencil,
  Play,
  Plus,
  Save,
  Settings2,
  Shapes,
  Trash2,
  X,
} from 'lucide-react';
import type { WorkspaceDraftSummary } from '../../drafts';
import type { HealthStatus, ProjectDocument, ProjectSummary, RenderBackend, RendererStatus, SceneDocument } from '../../types';
import type { BusyAction } from '../../workspace/types';

export type TopBarProps = {
  projectName: string;
  onProjectNameChange: (name: string) => void;
  currentProject: ProjectDocument | null;
  projectScenes: SceneDocument[];
  activeSceneId: string;
  saveLabel: string;
  busy: BusyAction;
  openingExample: boolean;
  renderActive: boolean;
  renderUnavailable: string | null;
  sceneExport: { label: string; detail: string };
  rendererBackend: RenderBackend;
  remoteRenderer: RendererStatus | null;
  health: HealthStatus | undefined;
  examples: ProjectDocument[];
  projects: ProjectSummary[];
  projectsWithDrafts: ReadonlySet<string | null>;
  recoverableStandaloneDrafts: WorkspaceDraftSummary[];
  sessionControl?: ReactNode;
  onSwitchScene: (sceneId: string) => void;
  onRenameScene: () => void;
  onDeleteScene: () => void;
  onDeleteProject: () => void;
  onNewProject: () => void;
  onCreateScene: () => void;
  onOpenExample: (exampleId: string) => void;
  onOpenProject: (projectId: string) => void;
  onExportProject: () => void;
  onImportProject: (event: ChangeEvent<HTMLInputElement>) => void;
  onSave: () => void;
  onCompile: () => void;
  onRender: () => void;
  onOpenRendererSettings: () => void;
};

export function TopBar({
  projectName,
  onProjectNameChange,
  currentProject,
  projectScenes,
  activeSceneId,
  saveLabel,
  busy,
  openingExample,
  renderActive,
  renderUnavailable,
  sceneExport,
  rendererBackend,
  remoteRenderer,
  health,
  examples,
  projects,
  projectsWithDrafts,
  recoverableStandaloneDrafts,
  sessionControl,
  onSwitchScene,
  onRenameScene,
  onDeleteScene,
  onDeleteProject,
  onNewProject,
  onCreateScene,
  onOpenExample,
  onOpenProject,
  onExportProject,
  onImportProject,
  onSave,
  onCompile,
  onRender,
  onOpenRendererSettings,
}: TopBarProps) {
  const importRef = useRef<HTMLInputElement>(null);

  return (
    <header className="topbar">
      <div className="brand-lockup">
        <div className="brand-mark"><Shapes size={18} strokeWidth={2.2} /></div>
        <div className="brand-name">manim<span>studio</span><small>EARLY ACCESS</small></div>
      </div>

      <div className="project-bar">
        <div className="project-crumb">WORKSPACE <span>/</span></div>
        <input
          aria-label="Project name"
          className="project-name"
          value={projectName}
          readOnly={openingExample}
          onChange={(event) => onProjectNameChange(event.target.value)}
        />
        {projectScenes.length > 0 && (
          <div className="open-control scene-control">
            <select
              aria-label="Active scene"
              value={activeSceneId}
              disabled={openingExample}
              onChange={(event) => onSwitchScene(event.target.value)}
            >
              {projectScenes.map((item) => (
                <option key={item.id} value={item.id}>{item.name}</option>
              ))}
            </select>
            <ChevronDown size={12} />
          </div>
        )}
        {projectScenes.length > 0 && (
          <div className="scene-actions">
            <button
              className="icon-button"
              onClick={onRenameScene}
              disabled={busy !== null || openingExample}
              aria-label="Rename scene"
              title="Rename this scene"
            >
              <Pencil size={12} />
            </button>
            <button
              className="icon-button"
              onClick={onDeleteScene}
              disabled={busy !== null || openingExample || projectScenes.length < 2}
              aria-label="Delete scene"
              title={projectScenes.length < 2 ? 'A project needs at least one scene' : 'Delete this scene'}
            >
              <X size={13} />
            </button>
          </div>
        )}
        <span
          className={`save-state ${saveLabel === 'Saved' ? '' : 'unsaved'}`}
          title={currentProject ? undefined : 'This project is not in your library yet. Save to keep it.'}
        >
          <span />{saveLabel}
        </span>
        {currentProject && (
          <button
            className="icon-button"
            onClick={onDeleteProject}
            disabled={busy !== null || openingExample}
            aria-label="Delete project"
            title="Delete project from your library"
          >
            <Trash2 size={13} />
          </button>
        )}
      </div>

      <div className="top-actions">
        <div className="engine-status-group">
          {/* The status is a live region with stable wording; the adjacent button opens Renderer & GPU Settings. */}
          {remoteRenderer ? (
            <div
              className={`engine-status ${remoteRenderer.available ? 'online' : 'offline'}`}
              role="status"
              aria-label="Renderer status"
              title={
                remoteRenderer.available
                  ? `Renders on ${remoteRenderer.name} (ManimCE ${remoteRenderer.manimCE}, ${remoteRenderer.sandbox === 'container' ? 'sandboxed' : 'unsandboxed'}, ${rendererBackend === 'opengl' ? 'OpenGL GPU' : 'Cairo CPU'})`
                  : renderUnavailable ?? undefined
              }
            >
              <span className="status-dot" />
              {remoteRenderer.available ? 'Renderer online' : remoteRenderer.configured ? 'Renderer offline' : 'No renderer'}
            </div>
          ) : (
            <div
              className={`engine-status ${health?.manimCE ? 'online' : 'offline'}`}
              role="status"
              aria-label="Renderer status"
              title={health?.manimCE
                ? `ManimCE ${health.manimCE} (${rendererBackend === 'opengl' ? 'OpenGL GPU' : 'Cairo CPU'})`
                : 'ManimCE not detected'}
            >
              <span className="status-dot" />
              {health?.manimCE ? 'ManimCE ready' : 'Manim unavailable'}
            </div>
          )}
          <button
            type="button"
            className="engine-settings-button"
            aria-label="Open renderer and GPU settings"
            title={`Renderer & GPU settings · ${rendererBackend === 'opengl' ? 'OpenGL GPU' : 'Cairo CPU'}${remoteRenderer?.name ? ` · ${remoteRenderer.name}` : ''}`}
            onClick={onOpenRendererSettings}
          >
            <Settings2 size={12} aria-hidden="true" />
            <span className="engine-backend-tag">{rendererBackend === 'opengl' ? 'GPU' : 'CPU'}</span>
          </button>
        </div>

        <button
          className="button button-quiet compact"
          onClick={onNewProject}
          title="New project"
          aria-label="New project"
          disabled={openingExample}
        >
          <FilePlus2 size={15} />
          <span className="top-action-label secondary">New</span>
        </button>

        <button
          className="button button-quiet compact"
          onClick={onCreateScene}
          title="Create scene"
          aria-label="Create scene"
          disabled={busy === 'save' || openingExample}
        >
          <Plus size={15} />
          <span className="top-action-label secondary">Scene</span>
        </button>

        <div className="open-control example-control">
          <Shapes size={14} />
          <select
            aria-label="Load example"
            value=""
            disabled={openingExample || !examples.length}
            onChange={(event) => onOpenExample(event.target.value)}
          >
            <option value="">{openingExample ? 'Opening' : 'Examples'}</option>
            {examples.map((example) => (
              <option key={example.id} value={example.id}>{example.name}</option>
            ))}
          </select>
          <ChevronDown size={12} />
        </div>

        <div className="open-control">
          <FolderOpen size={15} />
          <select
            aria-label="Open project"
            value=""
            disabled={openingExample}
            onChange={(event) => onOpenProject(event.target.value)}
          >
            <option value="">Open</option>
            {projects.map((item) => (
              <option key={item.id} value={item.id}>
                {item.name}{projectsWithDrafts.has(item.id) ? ' · unsaved changes' : ''}
              </option>
            ))}
            {recoverableStandaloneDrafts.map((item) => (
              <option key={item.key} value={`draft:${encodeURIComponent(item.key)}`}>
                Recover: {item.projectName}
              </option>
            ))}
          </select>
          <ChevronDown size={12} />
        </div>

        <button className="button button-quiet compact" onClick={onExportProject} aria-label="Export project">
          <ArrowDownToLine size={15} />
          <span className="top-action-label secondary">Export</span>
        </button>

        <button
          className="button button-outline compact"
          onClick={() => importRef.current?.click()}
          aria-label="Import project"
          disabled={openingExample}
        >
          <ArrowUpFromLine size={15} />
          <span className="top-action-label secondary">Import</span>
        </button>
        <input
          ref={importRef}
          type="file"
          accept="application/json,.json"
          hidden
          onChange={onImportProject}
        />

        <button
          className="button button-save compact"
          onClick={onSave}
          aria-label={busy === 'save' ? 'Saving project' : 'Save project'}
          disabled={busy === 'save' || openingExample}
        >
          <Save size={15} />
          <span className="top-action-label">{busy === 'save' ? 'Saving' : 'Save'}</span>
        </button>

        {sessionControl}

        <span className="top-separator" />

        <button
          className="button button-compile compact"
          onClick={onCompile}
          aria-label={busy === 'compile' ? 'Compiling scene' : 'Compile scene'}
          disabled={busy === 'compile' || openingExample}
        >
          <Code2 size={15} />
          <span className="top-action-label">{busy === 'compile' ? 'Compiling' : 'Compile'}</span>
        </button>

        <button
          className="button button-render compact"
          onClick={onRender}
          aria-label={busy === 'render' ? 'Starting render' : 'Render scene'}
          disabled={busy === 'render' || openingExample || renderActive || renderUnavailable !== null}
          title={renderUnavailable ?? `Render an MP4 at ${sceneExport.label} (${sceneExport.detail}). Change it with Render quality under the preview.`}
        >
          <Play size={14} fill="currentColor" />
          <span className="top-action-label">{busy === 'render' ? 'Starting' : renderActive ? 'Rendering' : 'Render'}</span>
          <span className="render-quality-tag">{sceneExport.label}</span>
        </button>
      </div>
    </header>
  );
}
