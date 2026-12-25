import { useEffect, useMemo, useRef, useState, type ChangeEvent } from 'react';
import {
  Captions,
  Download,
  LoaderCircle,
  Mic,
  Plus,
  Trash2,
  Upload,
  Volume2,
  VolumeX,
} from 'lucide-react';
import { usePlayheadTime, type PlayheadSource } from '../../hooks/usePlayheadTime';
import { api } from '../../api';
import { heldSeconds } from '../../audioHold';
import { useStudio } from '../../store';
import type { AudioClip, AudioClipKind, ProjectAsset } from '../../types';
import { fileSlug } from '../../workspace/projectDocuments';
import { useStudioQueryAudioCapabilities } from '../../workspace/queries';
import { downloadSubtitles } from '../../workspace/subtitles';
import type { WorkspaceMessage } from '../../workspace/types';

export type AudioPanelProps = {
  projectId: string | null;
  projectName: string;
  assets: ProjectAsset[];
  audioTracks: AudioClip[];
  transport: PlayheadSource;
  onAddClip: (clip: AudioClip) => void;
  onUpdateClip: (clipId: string, patch: Partial<AudioClip>) => void;
  onRemoveClip: (clipId: string) => void;
  onAssetCreated: (asset: ProjectAsset) => void;
  onMessage: (message: WorkspaceMessage | null) => void;
};

function isAudioAsset(asset: ProjectAsset): boolean {
  return asset.mediaType.startsWith('audio/') || /\.(wav|mp3|ogg|m4a|flac|aac|webm)$/i.test(asset.name);
}

function UsePlayheadButton({ transport, onUse }: { transport: PlayheadSource; onUse: (time: number) => void }) {
  const time = usePlayheadTime(transport);
  return (
    <button
      type="button"
      className="text-button"
      onClick={() => onUse(Number(transport.getTime().toFixed(2)))}
      title="Set start to current timeline playhead"
    >
      Use playhead ({time.toFixed(1)}s)
    </button>
  );
}

export function AudioPanel({
  projectId,
  projectName,
  assets,
  audioTracks,
  transport,
  onAddClip,
  onUpdateClip,
  onRemoveClip,
  onAssetCreated,
  onMessage,
}: AudioPanelProps) {
  const capabilitiesQuery = useStudioQueryAudioCapabilities();
  const capabilities = capabilitiesQuery.data;
  const disabledReason = capabilities?.disabledReason;
  const canProcessAudio = Boolean(capabilities && !disabledReason);

  const [scriptText, setScriptText] = useState('');
  const [label, setLabel] = useState('');
  const [startTime, setStartTime] = useState(0);
  const [provider, setProvider] = useState<'auto' | 'local' | 'openai'>('auto');
  const [selectedVoice, setSelectedVoice] = useState('');
  const [speed, setSpeed] = useState(1.0);
  const [synthesizing, setSynthesizing] = useState(false);
  const [uploadingAudio, setUploadingAudio] = useState(false);
  const [attachingAssetId, setAttachingAssetId] = useState('');
  const [peaksByAsset, setPeaksByAsset] = useState<Record<string, number[]>>({});
  // Assets whose probe failed are not retried on every render; re-attaching or reloading the panel tries again.
  const [failedProbeIds, setFailedProbeIds] = useState<ReadonlySet<string>>(() => new Set());

  const fileInputRef = useRef<HTMLInputElement>(null);
  const uploadKind = useRef<AudioClipKind>('voiceover');

  const audioAssets = useMemo(() => assets.filter(isAudioAsset), [assets]);

  const effectiveProvider = useMemo<'openai' | 'local' | null>(() => {
    if (!capabilities) return null;
    if (provider === 'openai') return capabilities.providers.openai.available ? 'openai' : null;
    if (provider === 'local') return capabilities.providers.local.available ? 'local' : null;
    return capabilities.defaultProvider;
  }, [capabilities, provider]);

  const availableVoices = useMemo(() => {
    if (!capabilities || !effectiveProvider) return [];
    return capabilities.providers[effectiveProvider].voices;
  }, [capabilities, effectiveProvider]);

  const timeline = useStudio((state) => state.timeline);
  const held = useMemo(() => heldSeconds(timeline, audioTracks), [audioTracks, timeline]);

  const activeVoice = availableVoices.includes(selectedVoice) ? selectedVoice : (availableVoices[0] ?? '');

  // Lazily probe waveform peaks for any attached clip whose peaks are neither cached nor known to fail.
  useEffect(() => {
    if (!projectId || !canProcessAudio) return;
    const missingAssetIds = Array.from(
      new Set(audioTracks.map((clip) => clip.assetId).filter((id) => !peaksByAsset[id] && !failedProbeIds.has(id))),
    );
    if (!missingAssetIds.length) return;

    const controller = new AbortController();
    void Promise.all(
      missingAssetIds.map(async (assetId) => {
        try {
          const probe = await api.probeAudioAsset(projectId, assetId, controller.signal);
          return { assetId, peaks: probe.peaks } as const;
        } catch {
          return { assetId, peaks: null } as const;
        }
      }),
    ).then((results) => {
      if (controller.signal.aborted) return;
      const probed = results.filter((item): item is { assetId: string; peaks: number[] } => item.peaks !== null);
      const failed = results.filter((item) => item.peaks === null).map((item) => item.assetId);
      if (probed.length) {
        setPeaksByAsset((prev) => {
          const next = { ...prev };
          for (const { assetId, peaks } of probed) next[assetId] = peaks;
          return next;
        });
      }
      if (failed.length) {
        setFailedProbeIds((prev) => new Set([...prev, ...failed]));
      }
    });

    return () => controller.abort();
  }, [audioTracks, canProcessAudio, failedProbeIds, peaksByAsset, projectId]);

  const sortedClips = useMemo(
    () => audioTracks.slice().sort((left, right) => left.start - right.start || left.id.localeCompare(right.id)),
    [audioTracks],
  );

  const hasCaptions = useMemo(
    () => audioTracks.some((clip) => !clip.muted && Boolean(clip.captionText?.trim())),
    [audioTracks],
  );

  const handleSynthesize = async () => {
    if (!canProcessAudio) return;
    if (!projectId) {
      onMessage({ kind: 'error', text: 'Save the project before generating voiceovers.' });
      return;
    }
    const text = scriptText.trim();
    if (!text) return;
    setSynthesizing(true);
    onMessage(null);
    try {
      const response = await api.synthesizeVoiceover(projectId, {
        text,
        label: label.trim() || null,
        start: Math.max(0, startTime),
        provider,
        voice: activeVoice || null,
        speed,
        volume: 1.0,
        kind: 'voiceover',
      });
      onAssetCreated(response.asset);
      setPeaksByAsset((prev) => ({ ...prev, [response.asset.id]: response.probe.peaks }));
      onAddClip(response.clip);
      setScriptText('');
      setLabel('');
      setStartTime(Number((response.clip.start + response.clip.duration + 0.25).toFixed(2)));
      onMessage({
        kind: 'success',
        text: `Generated ${response.probe.duration.toFixed(1)}s voiceover (${response.provider}) and added it at ${response.clip.start.toFixed(1)}s.`,
      });
    } catch (error) {
      onMessage({
        kind: 'error',
        text: error instanceof Error ? error.message : 'Voiceover synthesis failed.',
      });
    } finally {
      setSynthesizing(false);
    }
  };

  const handleUploadAudioFile = async (event: ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0];
    const kind = uploadKind.current;
    event.target.value = '';
    if (!file || !canProcessAudio) return;
    if (!projectId) {
      onMessage({ kind: 'error', text: 'Save the project before uploading audio files.' });
      return;
    }
    const playheadTime = transport.getTime();
    setUploadingAudio(true);
    onMessage(null);
    try {
      const uploaded = await api.uploadAsset(projectId, file);
      onAssetCreated(uploaded);
      const probe = await api.probeAudioAsset(projectId, uploaded.id);
      setPeaksByAsset((prev) => ({ ...prev, [uploaded.id]: probe.peaks }));
      const clip: AudioClip = {
        id: crypto.randomUUID(),
        label: uploaded.name.replace(/\.[^.]+$/, ''),
        kind,
        assetId: uploaded.id,
        start: Number(Math.max(0, playheadTime).toFixed(2)),
        trimStart: 0,
        duration: Number(probe.duration.toFixed(3)),
        // Music sits under a voice; a narration plays as it was recorded.
        volume: kind === 'music' ? 0.7 : 1,
        fadeIn: kind === 'music' ? 0.2 : 0,
        fadeOut: kind === 'music' ? 0.4 : 0,
        muted: false,
        captionText: null,
      };
      onAddClip(clip);
      onMessage({ kind: 'success', text: `Uploaded and attached ${uploaded.name} (${probe.duration.toFixed(1)}s).` });
    } catch (error) {
      onMessage({
        kind: 'error',
        text: error instanceof Error ? error.message : 'Audio upload or probing failed.',
      });
    } finally {
      setUploadingAudio(false);
    }
  };

  const handleAttachExistingAsset = async () => {
    if (!projectId || !attachingAssetId || !canProcessAudio) return;
    const asset = audioAssets.find((item) => item.id === attachingAssetId);
    if (!asset) return;
    const playheadTime = transport.getTime();
    setUploadingAudio(true);
    try {
      const probe = await api.probeAudioAsset(projectId, asset.id);
      setPeaksByAsset((prev) => ({ ...prev, [asset.id]: probe.peaks }));
      onAddClip({
        id: crypto.randomUUID(),
        label: asset.name.replace(/\.[^.]+$/, ''),
        kind: 'voiceover',
        assetId: asset.id,
        start: Number(Math.max(0, playheadTime).toFixed(2)),
        trimStart: 0,
        duration: Number(probe.duration.toFixed(3)),
        volume: 1.0,
        fadeIn: 0,
        fadeOut: 0,
        muted: false,
        captionText: null,
      });
      setAttachingAssetId('');
      onMessage({ kind: 'success', text: `Attached ${asset.name} at ${playheadTime.toFixed(1)}s.` });
    } catch (error) {
      onMessage({ kind: 'error', text: error instanceof Error ? error.message : 'Could not probe audio asset.' });
    } finally {
      setUploadingAudio(false);
    }
  };

  const handleExportSubtitles = (format: 'srt' | 'vtt') => {
    const ok = downloadSubtitles(audioTracks, format, fileSlug(projectName));
    if (!ok) {
      onMessage({ kind: 'error', text: 'Add caption text to at least one unmuted audio clip first.' });
    }
  };

  return (
    <div className="audio-panel">
      <div className="audio-studio-column">
        <div className="audio-section-head">
          <strong>Voice from text</strong>
          <span className="dim">
            {disabledReason ? 'Not available in this workspace'
              : effectiveProvider === 'local' ? 'Made on the computer that runs the API, free of charge'
              : effectiveProvider === 'openai' ? 'The text is sent to OpenAI, which charges for each voiceover'
                : capabilities ? 'No voice engine found' : ''}
          </span>
        </div>

        {disabledReason && (
          <div className="audio-save-hint" role="status">
            {disabledReason} Mute or remove existing clips to export a silent MP4.
          </div>
        )}
        {!projectId && !disabledReason && (
          <div className="audio-save-hint">
            Save this project first to generate voiceovers or upload audio tracks.
          </div>
        )}

        {!disabledReason && <div className="audio-tts-form">
          <textarea
            aria-label="Voiceover script"
            rows={2}
            maxLength={2000}
            value={scriptText}
            onChange={(event) => setScriptText(event.target.value)}
            placeholder="Write what the voice should say"
          />

          <div className="audio-tts-controls">
            <label>
              <span>Label</span>
              <input
                aria-label="Clip label"
                maxLength={120}
                value={label}
                onChange={(event) => setLabel(event.target.value)}
                placeholder="Intro narration"
              />
            </label>

            <label className="audio-start-field">
              <span>Start (s)</span>
              <div className="audio-inline-input">
                <input
                  aria-label="Voiceover start seconds"
                  type="number"
                  min={0}
                  step={0.1}
                  value={startTime}
                  onChange={(event) => setStartTime(Math.max(0, Number(event.target.value) || 0))}
                />
                <UsePlayheadButton transport={transport} onUse={setStartTime} />
              </div>
            </label>

            <label>
              <span>Engine</span>
              <select
                aria-label="TTS provider"
                value={provider}
                onChange={(event) => setProvider(event.target.value as 'auto' | 'local' | 'openai')}
              >
                <option value="auto">Auto</option>
                <option value="local" disabled={!capabilities?.providers.local.available}>
                  Local Voice
                </option>
                <option value="openai" disabled={!capabilities?.providers.openai.available}>
                  OpenAI TTS
                </option>
              </select>
            </label>

            <label>
              <span>Voice</span>
              <select
                aria-label="TTS voice"
                value={activeVoice}
                disabled={!availableVoices.length}
                onChange={(event) => setSelectedVoice(event.target.value)}
              >
                {availableVoices.length ? (
                  availableVoices.map((voice) => (
                    <option key={voice} value={voice}>{voice}</option>
                  ))
                ) : (
                  <option value="">{capabilitiesQuery.isLoading ? 'Loading…' : 'Unavailable'}</option>
                )}
              </select>
            </label>

            <label className="audio-speed-field">
              <span>Speed {speed.toFixed(2)}×</span>
              <input
                aria-label="Speech speed"
                className="range"
                type="range"
                min={0.5}
                max={2.0}
                step={0.05}
                value={speed}
                onChange={(event) => setSpeed(Number(event.target.value))}
              />
            </label>

            <button
              type="button"
              className="button button-save compact"
              disabled={!projectId || !scriptText.trim() || !effectiveProvider || synthesizing}
              onClick={() => void handleSynthesize()}
            >
              {synthesizing ? <LoaderCircle size={13} className="spin" /> : <Mic size={13} />}
              {synthesizing ? 'Making the voice' : 'Make voiceover'}
            </button>
          </div>
        </div>}

        <div className="audio-toolbar">
          {!disabledReason && <div className="audio-toolbar-group">
            <button
              type="button"
              className="button button-outline compact"
              disabled={!canProcessAudio || !projectId || uploadingAudio}
              onClick={() => { uploadKind.current = 'voiceover'; fileInputRef.current?.click(); }}
            >
              {uploadingAudio ? <LoaderCircle size={13} className="spin" /> : <Upload size={13} />}
              Upload narration
            </button>
            <button
              type="button"
              className="button button-outline compact"
              disabled={!projectId || uploadingAudio}
              onClick={() => { uploadKind.current = 'music'; fileInputRef.current?.click(); }}
            >
              Upload music
            </button>
            <input
              ref={fileInputRef}
              type="file"
              accept="audio/*,.wav,.mp3,.ogg,.m4a,.flac,.aac"
              hidden
              onChange={(event) => void handleUploadAudioFile(event)}
            />

            {audioAssets.length > 0 && (
              <div className="audio-attach-group">
                <select
                  aria-label="Attach uploaded audio asset"
                  value={attachingAssetId}
                  onChange={(event) => setAttachingAssetId(event.target.value)}
                >
                  <option value="">Add an uploaded file</option>
                  {audioAssets.map((asset) => (
                    <option key={asset.id} value={asset.id}>{asset.name}</option>
                  ))}
                </select>
                <button
                  type="button"
                  className="text-button"
                  disabled={!canProcessAudio || !attachingAssetId || uploadingAudio}
                  onClick={() => void handleAttachExistingAsset()}
                >
                  <Plus size={12} /> Attach
                </button>
              </div>
            )}
          </div>}

          <div className="audio-toolbar-group">
            <button
              type="button"
              className="text-button"
              disabled={!hasCaptions}
              onClick={() => handleExportSubtitles('srt')}
              title="Download SubRip (.srt) captions for all unmuted clips with caption text"
            >
              <Download size={12} /> Export SRT
            </button>
            <button
              type="button"
              className="text-button"
              disabled={!hasCaptions}
              onClick={() => handleExportSubtitles('vtt')}
              title="Download WebVTT (.vtt) captions for all unmuted clips with caption text"
            >
              <Captions size={12} /> Export VTT
            </button>
          </div>
        </div>
      </div>

      <div className="audio-mixer-column">
        <div className="audio-section-head">
          <strong>Tracks</strong>
          <span className="dim">Mixed into the MP4 when you render</span>
        </div>
        {held > 0 && <p className="audio-hold dim" role="note">The sound is about {held.toFixed(1)} s longer than the animation. The MP4 holds the last picture until it ends.</p>}

        {sortedClips.length === 0 ? (
          <div className="audio-empty">
            No audio clips attached yet. Generate a voiceover or upload background music to sync with your scene.
          </div>
        ) : (
          <div className="audio-clip-list">
            {sortedClips.map((clip) => {
              const peaks = peaksByAsset[clip.assetId];
              return (
                <div key={clip.id} className={`audio-clip-card ${clip.muted ? 'muted' : ''}`}>
                  <div className="audio-clip-header">
                    <select
                      aria-label={`Clip kind for ${clip.label}`}
                      value={clip.kind}
                      onChange={(event) => onUpdateClip(clip.id, { kind: event.target.value as AudioClipKind })}
                    >
                      <option value="voiceover">Voiceover</option>
                      <option value="music">Music</option>
                      <option value="sfx">SFX</option>
                    </select>
                    <input
                      aria-label={`Clip name ${clip.label}`}
                      className="audio-clip-title"
                      value={clip.label}
                      maxLength={120}
                      onChange={(event) => onUpdateClip(clip.id, { label: event.target.value })}
                    />
                    <span className="audio-clip-duration">
                      {clip.start.toFixed(1)}s–{(clip.start + clip.duration).toFixed(1)}s ({clip.duration.toFixed(1)}s)
                    </span>
                    <button
                      type="button"
                      className="icon-button tiny-button"
                      aria-label={clip.muted ? `Unmute ${clip.label}` : `Mute ${clip.label}`}
                      title={clip.muted ? 'Unmute clip' : 'Mute clip'}
                      onClick={() => onUpdateClip(clip.id, { muted: !clip.muted })}
                    >
                      {clip.muted ? <VolumeX size={13} /> : <Volume2 size={13} />}
                    </button>
                    <button
                      type="button"
                      className="icon-button tiny-button"
                      aria-label={`Remove ${clip.label}`}
                      title="Remove audio clip"
                      onClick={() => onRemoveClip(clip.id)}
                    >
                      <Trash2 size={12} />
                    </button>
                  </div>

                  {peaks && peaks.length > 0 && (
                    <div className="audio-waveform" aria-hidden="true">
                      {peaks.map((peak, index) => (
                        <span
                          key={index}
                          className={`waveform-bar kind-${clip.kind}`}
                          style={{ height: `${Math.max(10, Math.round(peak * 100))}%` }}
                        />
                      ))}
                    </div>
                  )}

                  <div className="audio-clip-controls">
                    <label>
                      Start
                      <input
                        type="number"
                        min={0}
                        step={0.1}
                        value={clip.start}
                        onChange={(event) => onUpdateClip(clip.id, { start: Math.max(0, Number(event.target.value) || 0) })}
                      />
                    </label>
                    <button
                      type="button"
                      className="text-button"
                      onClick={() => onUpdateClip(clip.id, { start: Number(transport.getTime().toFixed(2)) })}
                      title="Start this track at the time cursor"
                    >
                      To cursor
                    </button>
                    <label className="audio-vol-field">
                      Vol {Math.round(clip.volume * 100)}%
                      <input
                        className="range"
                        type="range"
                        min={0}
                        max={2}
                        step={0.05}
                        value={clip.volume}
                        onChange={(event) => onUpdateClip(clip.id, { volume: Number(event.target.value) })}
                      />
                    </label>
                    <label>
                      Fade in
                      <input
                        type="number"
                        min={0}
                        max={30}
                        step={0.1}
                        value={clip.fadeIn}
                        onChange={(event) => onUpdateClip(clip.id, { fadeIn: Math.max(0, Number(event.target.value) || 0) })}
                      />
                    </label>
                    <label>
                      Fade out
                      <input
                        type="number"
                        min={0}
                        max={30}
                        step={0.1}
                        value={clip.fadeOut}
                        onChange={(event) => onUpdateClip(clip.id, { fadeOut: Math.max(0, Number(event.target.value) || 0) })}
                      />
                    </label>
                  </div>

                  <div className="audio-clip-footer">
                    <input
                      aria-label={`Caption text for ${clip.label}`}
                      className="audio-caption-input"
                      placeholder="What is said. Gives subtitles and words to snap to"
                      value={clip.captionText ?? ''}
                      onChange={(event) => onUpdateClip(clip.id, { captionText: event.target.value || null })}
                    />
                    {projectId && (
                      <audio
                        className="audio-clip-player"
                        controls
                        preload="none"
                        src={api.assetUrl(projectId, clip.assetId)}
                      />
                    )}
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </div>
    </div>
  );
}
