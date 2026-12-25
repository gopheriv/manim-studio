import { useRef, useState, type FormEvent } from 'react';
import { Check, Cloud, Copy, Cpu, LoaderCircle, RefreshCw, Server, Sigma, Sparkles, X } from 'lucide-react';
import { useQueryClient } from '@tanstack/react-query';
import { api } from '../../api';
import { useModalFocus } from '../../modalFocus';
import { backendName } from '../../renderRecovery';
import type {
  BackendChoice,
  FormulaEngine,
  HealthStatus,
  RendererConnectionTestResponse,
  RendererStatus,
} from '../../types';
import { queryKeys } from '../../workspace/queries';

export type RendererSettingsDialogProps = {
  open: boolean;
  renderer: RendererStatus | undefined;
  health: HealthStatus | undefined;
  selectedBackend: BackendChoice;
  selectedFormulas: FormulaEngine;
  onClose: () => void;
  onSaved: (updated: RendererStatus | null, backend: BackendChoice, formulas: FormulaEngine) => void;
};

export default function RendererSettingsDialog({
  open,
  renderer,
  health,
  selectedBackend,
  selectedFormulas,
  onClose,
  onSaved,
}: RendererSettingsDialogProps) {
  if (!open) return null;
  return (
    <RendererSettingsDialogContent
      key={renderer ? 'ready' : 'waiting'} // The saved choices arrive with the first answer.
      renderer={renderer}
      health={health}
      selectedBackend={selectedBackend}
      selectedFormulas={selectedFormulas}
      onClose={onClose}
      onSaved={onSaved}
    />
  );
}

// The same commands as in docs/COLAB_GUIDE.md and the notebook; a test compares them.
const COLAB_COMMANDS = `# 1. Start a Colab session with a graphics card
colab new -s m2m-render --gpu T4

# 2. When the notebook runs there, forward its port 8000 to port 18000 here
ssh -N -L 127.0.0.1:18000:127.0.0.1:8000 -o "ProxyCommand=colab ssh --proxy-mode -s m2m-render" root@colab`;

function RendererSettingsDialogContent({
  renderer,
  health,
  selectedBackend,
  selectedFormulas,
  onClose,
  onSaved,
}: Omit<RendererSettingsDialogProps, 'open'>) {
  const queryClient = useQueryClient();
  const dialogRef = useRef<HTMLFormElement>(null);

  const configurable = Boolean(renderer?.configurable);
  const [queueMode, setQueueMode] = useState<'local' | 'remote'>(renderer?.mode ?? 'local');
  const [backend, setBackend] = useState<BackendChoice>(selectedBackend);
  const [formulas, setFormulas] = useState<FormulaEngine>(selectedFormulas);
  const [url, setUrl] = useState(renderer?.remoteConfig?.url ?? 'http://127.0.0.1:18000');
  const [name, setName] = useState(renderer?.remoteConfig?.name ?? 'Colab GPU Renderer');
  const [token, setToken] = useState('');
  const [tokenFile, setTokenFile] = useState(renderer?.remoteConfig?.tokenFile ?? '');
  const [saving, setSaving] = useState(false);
  const [testing, setTesting] = useState(false);
  const [checking, setChecking] = useState(false);
  const [testResult, setTestResult] = useState<RendererConnectionTestResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);

  useModalFocus(true, dialogRef, onClose, !saving);

  const capabilities = renderer?.backends;
  const manimVersion = renderer?.manimCE ?? health?.manimCE ?? null;
  const latexReady = renderer?.latex ?? health?.latex ?? false;
  const ffmpegReady = health?.ffmpeg ?? false;

  const handleCheck = async () => {
    setChecking(true);
    setError(null);
    try {
      queryClient.setQueryData(queryKeys.renderer, await api.testRenderer());
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not check the renderer.');
    } finally {
      setChecking(false);
    }
  };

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
      onSaved(null, backend, formulas);
      onClose();
      return;
    }

    setSaving(true);
    try {
      const updated = await api.updateRendererConfig({
        queueMode,
        defaultBackend: backend,
        // Only a different choice is stored: the default follows whether the renderer has LaTeX.
        ...(formulas === renderer?.defaultFormulas ? {} : { defaultFormulas: formulas }),
        url: queueMode === 'remote' ? url.trim() : (url.trim() || null),
        name: name.trim() || null,
        token: token.trim() || null,
        tokenFile: tokenFile.trim() || null,
      });
      queryClient.setQueryData(queryKeys.renderer, updated);
      void queryClient.invalidateQueries({ queryKey: queryKeys.health });
      onSaved(updated, backend, formulas);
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

        {!renderer && <p role="status">Checking what this renderer can do…</p>}
        {renderer && <div className="renderer-cap-grid" aria-label="Detected engine capabilities">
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
            OpenGL {capabilities?.opengl ? 'tested' : 'unavailable'}
          </span>
          <span className={`cap-badge ${capabilities?.nvenc || capabilities?.gpuName ? 'ok' : 'muted'}`}>
            {capabilities?.gpuName
              ? `GPU: ${capabilities.gpuName}`
              : capabilities?.nvenc
                ? 'NVENC tested'
                : 'CPU encoder'}
          </span>
          <span className={`cap-badge ${renderer?.colabCliAvailable ? 'ok' : 'muted'}`}>
            Colab CLI {renderer?.colabCliAvailable ? 'ready' : 'not installed'}
          </span>
          <button type="button" className="link" disabled={checking} onClick={() => void handleCheck()}>{checking ? 'Checking…' : 'Check again'}</button>
        </div>}

        <div className="account-section">
          <h3><Sparkles size={13} /> Rendering Backend</h3>
          <div className="renderer-choice-row three" role="radiogroup" aria-label="Rendering backend">
            <label className={`renderer-choice ${backend === 'auto' ? 'selected' : ''}`}>
              <input type="radio" name="rendererBackend" value="auto" checked={backend === 'auto'} onChange={() => setBackend('auto')} />
              <div>
                <strong>{backendName('auto')}</strong>
                <small>The graphics card for 3D scenes, Cairo for everything else.</small>
              </div>
            </label>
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
          {backend !== 'cairo' && queueMode === 'local' && capabilities && !capabilities.opengl && (
            <p className="account-notice account-notice-error">
              The graphics card cannot be used here: {capabilities.openglDetail ?? 'no working OpenGL was found.'}
              {backend === 'auto' ? ' Every scene will use Cairo.' : ' Use Cairo or a renderer with a graphics card.'}
            </p>
          )}
        </div>

        <div className="account-section">
          <h3><Sigma size={13} /> Formulas</h3>
          <div className="renderer-choice-row" role="radiogroup" aria-label="Formulas">
            {([['latex', 'LaTeX', 'The usual Manim formulas. Needs LaTeX on the computer that renders.'],
              ['builtin', 'Built-in', 'Needs no LaTeX. Formulas use a math font of this computer and look slightly different.']] as const).map(([value, name, text]) => (
              <label key={value} className={`renderer-choice ${formulas === value ? 'selected' : ''}`}>
                <input type="radio" name="formulas" value={value} checked={formulas === value} onChange={() => setFormulas(value)} />
                <div><strong>{name}</strong><small>{text}</small></div>
              </label>
            ))}
          </div>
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
                <small>Render on a private Tailscale host, or on Colab (experimental).</small>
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
              <summary>Connect a Google Colab GPU notebook (experimental)</summary>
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
          <button type="submit" className="button button-save compact" disabled={saving || !renderer}>
            {saving ? <LoaderCircle size={14} className="spin" /> : <Check size={14} />}
            {saving ? 'Applying…' : configurable ? 'Save & Switch' : 'Apply Backend'}
          </button>
        </div>
      </form>
    </div>
  );
}
