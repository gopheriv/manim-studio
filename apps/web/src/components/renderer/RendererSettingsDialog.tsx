import { useRef, useState, type FormEvent } from 'react';
import { Check, Cloud, Copy, Cpu, LoaderCircle, RefreshCw, Server, Sparkles, X } from 'lucide-react';
import { useQueryClient } from '@tanstack/react-query';
import { api } from '../../api';
import { useModalFocus } from '../../modalFocus';
import type {
  HealthStatus,
  RenderBackend,
  RendererConnectionTestResponse,
  RendererStatus,
} from '../../types';
import { queryKeys } from '../../workspace/queries';

export type RendererSettingsDialogProps = {
  open: boolean;
  renderer: RendererStatus | undefined;
  health: HealthStatus | undefined;
  selectedBackend: RenderBackend;
  onClose: () => void;
  onSaved: (updated: RendererStatus | null, backend: RenderBackend) => void;
};

export default function RendererSettingsDialog({
  open,
  renderer,
  health,
  selectedBackend,
  onClose,
  onSaved,
}: RendererSettingsDialogProps) {
  if (!open) return null;
  return (
    <RendererSettingsDialogContent
      renderer={renderer}
      health={health}
      selectedBackend={selectedBackend}
      onClose={onClose}
      onSaved={onSaved}
    />
  );
}

const COLAB_COMMANDS = `# 1. Start a GPU runtime on Google Colab
colab new --gpu T4

# 2. Forward Colab port 8000 to local port 18000
colab ssh --proxy-mode -- -N -L 18000:127.0.0.1:8000`;

function RendererSettingsDialogContent({
  renderer,
  health,
  selectedBackend,
  onClose,
  onSaved,
}: Omit<RendererSettingsDialogProps, 'open'>) {
  const queryClient = useQueryClient();
  const dialogRef = useRef<HTMLFormElement>(null);

  const configurable = Boolean(renderer?.configurable);
  const [queueMode, setQueueMode] = useState<'local' | 'remote'>(renderer?.mode ?? 'local');
  const [backend, setBackend] = useState<RenderBackend>(selectedBackend);
  const [url, setUrl] = useState(renderer?.remoteConfig?.url ?? 'http://127.0.0.1:18000');
  const [name, setName] = useState(renderer?.remoteConfig?.name ?? 'Colab GPU Renderer');
  const [token, setToken] = useState('');
  const [tokenFile, setTokenFile] = useState(renderer?.remoteConfig?.tokenFile ?? '');
  const [saving, setSaving] = useState(false);
  const [testing, setTesting] = useState(false);
  const [testResult, setTestResult] = useState<RendererConnectionTestResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);

  useModalFocus(true, dialogRef, onClose, !saving);

  const capabilities = renderer?.backends;
  const manimVersion = renderer?.manimCE ?? health?.manimCE ?? null;
  const latexReady = renderer?.latex ?? health?.latex ?? false;
  const ffmpegReady = health?.ffmpeg ?? false;

  const handleTest = async () => {
    setTesting(true);
    setError(null);
    setTestResult(null);
    try {
      const result = await api.testRendererConnection({
        url: url.trim(),
        name: name.trim() || null,
        token: token.trim() || null,
        tokenFile: tokenFile.trim() || null,
      });
      setTestResult(result);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Connection test failed.');
    } finally {
      setTesting(false);
    }
  };

  const handleSubmit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setError(null);

    if (!configurable) {
      onSaved(null, backend);
      onClose();
      return;
    }

    setSaving(true);
    try {
      const updated = await api.updateRendererConfig({
        queueMode,
        defaultBackend: backend,
        url: queueMode === 'remote' ? url.trim() : (url.trim() || null),
        name: name.trim() || null,
        token: token.trim() || null,
        tokenFile: tokenFile.trim() || null,
      });
      queryClient.setQueryData(queryKeys.renderer, updated);
      void queryClient.invalidateQueries({ queryKey: queryKeys.health });
      onSaved(updated, backend);
      onClose();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not update renderer settings.');
    } finally {
      setSaving(false);
    }
  };

  const handleCopyCommands = async () => {
    try {
      await navigator.clipboard.writeText(COLAB_COMMANDS);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1800);
    } catch {
      // Clipboard may be unavailable in restricted contexts.
    }
  };

  return (
    <div
      className="dialog-backdrop account-backdrop"
      onMouseDown={(event) => {
        if (event.target === event.currentTarget && !saving) onClose();
      }}
    >
      <form
        ref={dialogRef}
        className="saved-graph-dialog renderer-dialog"
        role="dialog"
        aria-modal="true"
        aria-labelledby="renderer-settings-title"
        onSubmit={(event) => void handleSubmit(event)}
      >
        <div className="account-dialog-heading">
          <div>
            <div className="dialog-eyebrow">RENDER ENGINE</div>
            <h2 id="renderer-settings-title">Renderer & GPU Settings</h2>
          </div>
          <button
            type="button"
            className="icon-button"
            aria-label="Close renderer settings"
            disabled={saving}
            onClick={onClose}
          >
            <X size={15} />
          </button>
        </div>

        <p>
          Choose between exact Cairo CPU rendering and hardware-accelerated OpenGL GPU rendering,
          or connect a private / Google Colab GPU renderer over a loopback or Tailscale tunnel.
        </p>

        <div className="renderer-cap-grid" aria-label="Detected engine capabilities">
          <span className={`cap-badge ${manimVersion ? 'ok' : 'warn'}`}>
            ManimCE {manimVersion ?? 'missing'}
          </span>
          <span className={`cap-badge ${ffmpegReady ? 'ok' : 'warn'}`}>
            FFmpeg {ffmpegReady ? 'ready' : 'missing'}
          </span>
          <span className={`cap-badge ${latexReady ? 'ok' : 'muted'}`}>
            LaTeX {latexReady ? 'ready' : 'not detected'}
          </span>
          <span className={`cap-badge ${capabilities?.opengl ? 'ok' : 'muted'}`}>
            OpenGL {capabilities?.opengl ? 'available' : 'unavailable'}
          </span>
          <span className={`cap-badge ${capabilities?.nvenc || capabilities?.gpuName ? 'ok' : 'muted'}`}>
            {capabilities?.gpuName
              ? `GPU: ${capabilities.gpuName}`
              : capabilities?.nvenc
                ? 'NVENC ready'
                : 'CPU encoder'}
          </span>
          <span className={`cap-badge ${renderer?.colabCliAvailable ? 'ok' : 'muted'}`}>
            Colab CLI {renderer?.colabCliAvailable ? 'ready' : 'not installed'}
          </span>
        </div>

        <div className="account-section">
          <h3><Sparkles size={13} /> Rendering Backend</h3>
          <div className="renderer-choice-row" role="radiogroup" aria-label="Rendering backend">
            <label className={`renderer-choice ${backend === 'cairo' ? 'selected' : ''}`}>
              <input
                type="radio"
                name="rendererBackend"
                value="cairo"
                checked={backend === 'cairo'}
                onChange={() => setBackend('cairo')}
              />
              <div>
                <strong>Cairo (CPU)</strong>
                <small>Exact 2D vector, MathTex, and full visual-check support.</small>
              </div>
            </label>
            <label className={`renderer-choice ${backend === 'opengl' ? 'selected' : ''}`}>
              <input
                type="radio"
                name="rendererBackend"
                value="opengl"
                checked={backend === 'opengl'}
                onChange={() => setBackend('opengl')}
              />
              <div>
                <strong>OpenGL (GPU)</strong>
                <small>Fast ModernGL 3D surfaces and high-FPS camera motion.</small>
              </div>
            </label>
          </div>
          {backend === 'opengl' && queueMode === 'local' && capabilities && !capabilities.opengl && (
            <p className="account-notice account-notice-error">
              ModernGL / OpenGL was not detected on this local host. Install moderngl or switch to a GPU remote renderer.
            </p>
          )}
        </div>

        <div className="account-section">
          <h3><Server size={13} /> Execution Target</h3>
          {!configurable && (
            <p>
              Remote renderer routing is managed by the server administrator in hosted mode. You can still switch Cairo / OpenGL for this session.
            </p>
          )}
          <div className="renderer-choice-row" role="radiogroup" aria-label="Execution target">
            <label className={`renderer-choice ${queueMode === 'local' ? 'selected' : ''} ${!configurable ? 'disabled' : ''}`}>
              <input
                type="radio"
                name="queueMode"
                value="local"
                disabled={!configurable}
                checked={queueMode === 'local'}
                onChange={() => setQueueMode('local')}
              />
              <div>
                <strong><Cpu size={12} /> Local machine</strong>
                <small>Render directly on this computer.</small>
              </div>
            </label>
            <label className={`renderer-choice ${queueMode === 'remote' ? 'selected' : ''} ${!configurable ? 'disabled' : ''}`}>
              <input
                type="radio"
                name="queueMode"
                value="remote"
                disabled={!configurable}
                checked={queueMode === 'remote'}
                onChange={() => setQueueMode('remote')}
              />
              <div>
                <strong><Cloud size={12} /> Remote / Colab GPU</strong>
                <small>Offload renders to Colab or a private Tailscale GPU host.</small>
              </div>
            </label>
          </div>

          {queueMode === 'remote' && configurable && (
            <div className="renderer-remote-fields">
              <label className="dialog-field">
                <span>Renderer URL <small>loopback tunnel or Tailscale only</small></span>
                <input
                  data-autofocus
                  required
                  value={url}
                  onChange={(event) => setUrl(event.target.value)}
                  placeholder="http://127.0.0.1:18000"
                />
              </label>
              <label className="dialog-field">
                <span>Display name</span>
                <input
                  maxLength={60}
                  value={name}
                  onChange={(event) => setName(event.target.value)}
                  placeholder="Colab T4 GPU"
                />
              </label>
              <label className="dialog-field">
                <span>
                  Bearer token{' '}
                  <small>
                    {renderer?.remoteConfig?.hasToken
                      ? 'saved on disk — leave blank to keep'
                      : 'stored in local data/renderer_runtime.token'}
                  </small>
                </span>
                <input
                  type="password"
                  autoComplete="off"
                  value={token}
                  onChange={(event) => setToken(event.target.value)}
                  placeholder={renderer?.remoteConfig?.hasToken ? '••••••••••••••••' : 'Paste renderer token (24+ chars)'}
                />
              </label>
              <label className="dialog-field">
                <span>Token file path <small>optional alternative to pasting token</small></span>
                <input
                  value={tokenFile}
                  onChange={(event) => setTokenFile(event.target.value)}
                  placeholder="C:\Users\...\renderer.token"
                />
              </label>

              <div className="renderer-test-row">
                <button
                  type="button"
                  className="button button-outline compact"
                  disabled={testing || saving || !url.trim()}
                  onClick={() => void handleTest()}
                >
                  {testing ? <LoaderCircle size={13} className="spin" /> : <RefreshCw size={13} />}
                  {testing ? 'Testing…' : 'Test connection'}
                </button>
              </div>

              {testResult && (
                <div className={`account-notice ${testResult.available ? 'account-notice-success' : 'account-notice-error'}`}>
                  <strong>{testResult.available ? 'Connected and compatible' : 'Connection issue'}</strong>
                  {' · '}
                  {testResult.manimCE ? `ManimCE ${testResult.manimCE}` : 'ManimCE unknown'}
                  {testResult.backends?.opengl ? ' · OpenGL ready' : ''}
                  {testResult.backends?.gpuName ? ` · ${testResult.backends.gpuName}` : ''}
                  {testResult.latex ? ' · LaTeX ready' : ''}
                  {testResult.detail ? ` — ${testResult.detail}` : ''}
                </div>
              )}
            </div>
          )}

          {configurable && (
            <details className="colab-helper">
              <summary>Quick-connect Google Colab GPU notebook</summary>
              <p>
                Run <code>notebooks/01_colab_remote_renderer.ipynb</code> on a Colab T4/L4/A100 runtime,
                tunnel port <code>8000</code> locally, then paste the URL and token above.
              </p>
              <pre>{COLAB_COMMANDS}</pre>
              <button type="button" className="text-button" onClick={() => void handleCopyCommands()}>
                {copied ? <Check size={12} /> : <Copy size={12} />}
                {copied ? 'Copied commands' : 'Copy PowerShell commands'}
              </button>
            </details>
          )}
        </div>

        {error && <p className="account-notice account-notice-error" role="alert">{error}</p>}

        <div className="dialog-actions">
          <button type="button" className="button button-quiet compact" disabled={saving} onClick={onClose}>
            Cancel
          </button>
          <button type="submit" className="button button-save compact" disabled={saving}>
            {saving ? <LoaderCircle size={14} className="spin" /> : <Check size={14} />}
            {saving ? 'Applying…' : configurable ? 'Save & Switch' : 'Apply Backend'}
          </button>
        </div>
      </form>
    </div>
  );
}
