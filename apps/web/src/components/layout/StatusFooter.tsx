import { browserWorkspace } from '../../api';
import type { HealthStatus, RendererStatus } from '../../types';
import { workspaceLabel } from '../../workspaceLabels';

export function StatusFooter({
  remoteRenderer,
  health,
}: {
  remoteRenderer: RendererStatus | null;
  health: HealthStatus | undefined;
}) {
  return (
    <footer className="app-footer">
      <span>MANIM STUDIO <b>0.1.0</b></span>
      <span>
        {remoteRenderer ? (
          <>
            {remoteRenderer.available
              ? `Rendering on ${remoteRenderer.name} · ManimCE ${remoteRenderer.manimCE}`
              : remoteRenderer.configured
                ? `Renderer ${remoteRenderer.name} offline`
                : 'No renderer connected'}
          </>
        ) : (
          <>
            {health?.manimCE ? `ManimCE ${health.manimCE}` : 'ManimCE offline'}
            <i />
            {health?.ffmpeg ? 'FFmpeg ready' : 'FFmpeg missing'}
            <i />
            {health?.latex ? 'LaTeX ready' : 'LaTeX missing'}
          </>
        )}
      </span>
      <span>{workspaceLabel(browserWorkspace())}</span>
    </footer>
  );
}
