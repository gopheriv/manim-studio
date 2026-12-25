import { useRef, type ChangeEvent, type ReactNode } from 'react';
import { Redo2, Undo2 } from 'lucide-react';
import type { WorkspaceDraftSummary } from '../../drafts';
import type { LayoutMode } from '../../hooks/useWorkbench';
import type { ProjectDocument, ProjectSummary, RenderJob, SceneConfig, SceneDocument } from '../../types';
import { IS_MAC } from '../../workspace/projectDocuments';
import type { BusyAction } from '../../workspace/types';
import { MenuBar, PickMenu, type Menu, type MenuItem } from './MenuBar';

const COMMAND = IS_MAC ? '⌘' : 'Ctrl+';
const MODES: Array<[LayoutMode, string]> = [['stage', 'Stage'], ['split', 'Split'], ['graph', 'Graph']];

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
  renderJob: RenderJob | null;
  renderUnavailable: string | null;
  sceneExport: { label: string; detail: string };
  quality: SceneConfig['quality'];
  qualityDetails: Record<SceneConfig['quality'], { label: string; detail: string }>;
  examples: ProjectDocument[];
  projects: ProjectSummary[];
  projectsWithDrafts: ReadonlySet<string | null>;
  recoverableStandaloneDrafts: WorkspaceDraftSummary[];
  sessionControl?: ReactNode;
  mode: LayoutMode;
  canUndo: boolean;
  canRedo: boolean;
  editItems: MenuItem[];
  viewItems: MenuItem[];
  onModeChange: (mode: LayoutMode) => void;
  onUndo: () => void;
  onRedo: () => void;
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
  onExportCode?: () => void;
  onRender: () => void;
  onCancelRender: () => void;
  onQualityChange: (quality: SceneConfig['quality']) => void;
  onOpenRendererSettings: () => void;
};

export function TopBar(props: TopBarProps) {
  const {
    projectName, currentProject, projectScenes, activeSceneId, saveLabel, busy, openingExample, renderActive, renderUnavailable,
    sceneExport, quality, qualityDetails, examples, projects, projectsWithDrafts, recoverableStandaloneDrafts, mode,
  } = props;
  const importRef = useRef<HTMLInputElement>(null);
  const locked = busy !== null || openingExample;

  const names = projects.map((item) => item.name);
  const savedAt = (item: ProjectSummary) => new Date(item.updatedAt).toLocaleString([], { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' });
  const open: MenuItem[] = [
    ...projects.map((item): MenuItem => ({
      label: `${item.name}${projectsWithDrafts.has(item.id) ? ' · unsaved changes' : ''}`,
      checked: item.id === currentProject?.id, run: () => props.onOpenProject(item.id), title: `Last saved ${savedAt(item)}`,
      // Projects with the same name are told apart by when they were saved.
      keys: names.indexOf(item.name) !== names.lastIndexOf(item.name) ? savedAt(item) : undefined,
    })),
    ...recoverableStandaloneDrafts.map((item): MenuItem => ({
      label: `Recover: ${item.projectName}`, run: () => props.onOpenProject(`draft:${encodeURIComponent(item.key)}`),
    })),
  ];
  const menus: Menu[] = [
    { id: 'file', label: 'File', items: [
      { label: 'New project', run: props.onNewProject },
      { label: busy === 'save' ? 'Saving' : 'Save project', keys: `${COMMAND}S`, run: props.onSave, disabled: busy === 'save' },
      { label: 'Import project', run: () => importRef.current?.click() },
      { label: 'Export project', run: props.onExportProject },
      { rule: true },
      { label: 'Compile Python', keys: `${COMMAND}Enter`, run: props.onCompile, disabled: busy === 'compile' },
      { label: 'Export Python', run: () => props.onExportCode?.(), disabled: !props.onExportCode },
      { label: 'Render scene', run: props.onRender, disabled: busy === 'render' || renderActive || renderUnavailable !== null, title: renderUnavailable ?? undefined },
      { label: 'Renderer and GPU settings', run: props.onOpenRendererSettings },
      { rule: true },
      { label: 'Delete project', run: props.onDeleteProject, disabled: !currentProject || locked, danger: true },
    ] },
    { id: 'edit', label: 'Edit', items: props.editItems },
    { id: 'view', label: 'View', items: props.viewItems },
    { id: 'open', label: 'Open', items: [
      ...(open.length ? [{ heading: 'Your projects' }, ...open, { rule: true } as const] : []),
      { heading: 'Examples' },
      ...examples.map((example): MenuItem => ({ label: example.name, run: () => props.onOpenExample(example.id) })),
    ] },
  ];
  const sceneMenu: Menu = { id: 'scene', label: 'Scene', items: [
    ...projectScenes.map((scene): MenuItem => ({ label: scene.name, checked: scene.id === activeSceneId, run: () => { if (scene.id !== activeSceneId) props.onSwitchScene(scene.id); } })),
    ...(projectScenes.length ? [{ rule: true } as const] : []),
    { label: 'Create scene', run: props.onCreateScene, disabled: busy === 'save' },
    { label: 'Rename scene', run: props.onRenameScene, disabled: locked || !projectScenes.length },
    { label: 'Delete scene', run: props.onDeleteScene, disabled: locked || projectScenes.length < 2, danger: true,
      title: projectScenes.length < 2 ? 'A project needs at least one scene' : undefined },
  ] };

  return (
    <header className="bar">
      <div className="bar-start">
      <span className="brand" data-weight="brand">
        <svg className="mark" viewBox="0 0 24 24" width="22" height="22" aria-hidden="true" fill="none" stroke="currentColor" strokeWidth="1.5">
          <circle cx="12" cy="12" r="9.5" /><path d="M12 2.5v3M12 18.5v3M2.5 12h3M18.5 12h3" />
          <path className="mark-wave" d="M6 13.5c2 -7 4 -7 6 -1.5s4 5.5 6 -1.5" />
        </svg>
        <span className="brand-name">Manim Studio</span>
      </span>
      <MenuBar menus={[...menus, sceneMenu]} disabled={openingExample} />
      <div className="doc">
        <input aria-label="Project name" className="name" value={projectName} readOnly={openingExample} spellCheck={false}
          onChange={(event) => props.onProjectNameChange(event.target.value)} />
        {projectScenes.length > 1 && <span className="scene-name cut dim">{projectScenes.find((scene) => scene.id === activeSceneId)?.name}</span>}
        <span className={`save-state${saveLabel === 'Saved' ? '' : ' unsaved'}`}
          title={currentProject ? undefined : 'This project is not in your library yet. Save to keep it.'}>{saveLabel}</span>
      </div>
      </div>
      <div className="modes" role="group" aria-label="Layout">
        {MODES.map(([id, label], index) => (
          <button key={id} type="button" className={`tab${mode === id ? ' on' : ''}`} aria-pressed={mode === id} title={`${label} (${index + 1})`}
            onClick={() => props.onModeChange(id)}>{label}</button>
        ))}
      </div>
      <div className="acts">
        {props.sessionControl}
        <button type="button" className="icon" aria-label="Undo" title={`Undo (${COMMAND}Z)`} disabled={!props.canUndo} onClick={props.onUndo}><Undo2 size={16} /></button>
        <button type="button" className="icon" aria-label="Redo" title={`Redo (${COMMAND}Y)`} disabled={!props.canRedo} onClick={props.onRedo}><Redo2 size={16} /></button>
        <span className="vr" />
        <PickMenu label="Render quality" disabled={renderActive || openingExample} items={(['preview', 'production'] as const).map((value) => ({
          label: value === 'preview' ? 'Preview' : 'Production', keys: `${qualityDetails[value].label} · ${qualityDetails[value].detail}`, checked: quality === value,
          run: () => props.onQualityChange(value),
        }))}><span className="mono">{sceneExport.label}</span></PickMenu>
        {/* The panel under the stage announces the progress; this repeats it where Render was. */}
        {renderActive && props.renderJob?.progress?.percent != null && <span className="bar-progress" aria-hidden="true">
          <span className="meter"><span className="fill" style={{ width: `${props.renderJob.progress.percent}%` }} /></span>
          <span className="mono">{Math.floor(props.renderJob.progress.percent)}%</span>
        </span>}
        {renderActive
          ? <button type="button" className="btn" onClick={props.onCancelRender}>Cancel</button>
          : <button type="button" className="btn primary" aria-label={busy === 'render' ? 'Starting render' : 'Render scene'}
              title={renderUnavailable ?? `Render an MP4 at ${sceneExport.label} (${sceneExport.detail})`}
              disabled={busy === 'render' || openingExample || renderUnavailable !== null} onClick={props.onRender}>
              {busy === 'render' ? 'Starting' : 'Render'}
            </button>}
      </div>
      <input ref={importRef} type="file" accept="application/json,.json" hidden onChange={props.onImportProject} />
    </header>
  );
}
