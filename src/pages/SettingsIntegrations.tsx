import {
  Check,
  Copy,
  HardDrive,
  Radio,
  RefreshCw,
  Server,
  Sliders,
  Webhook,
} from 'lucide-react';
import {useState} from 'react';
import {
  patchRuntimeSettings,
  type RuntimeSettingsRecord,
  type SyncStatusResponse,
  type SystemInfoResponse,
} from '../lib/api';
import {
  FluentExpander,
  FluentStatusBadge,
  FluentToggleSwitch,
} from '../components/FluentControls';

export interface SettingsIntegrationsProps {
  systemInfo: SystemInfoResponse | null;
  syncStatus: SyncStatusResponse | null;
  runtimeSettings: RuntimeSettingsRecord | null;
  onRuntimeSettingsUpdated: (next: RuntimeSettingsRecord) => void;
  onRefreshSystemInfo: () => void;
  onRefreshJellyfin: (scope: 'music' | 'video') => void;
  onSyncArr: () => void;
  onMarkControl4Scanned: () => void;
  onNotify: (message: string, tone?: 'success' | 'danger' | 'info') => void;
}

function integrationTone(status?: string): 'success' | 'danger' | 'neutral' {
  if (status === 'connected') return 'success';
  if (status === 'unreachable') return 'danger';
  return 'neutral';
}

export function SettingsIntegrations({
  systemInfo,
  syncStatus,
  runtimeSettings,
  onRuntimeSettingsUpdated,
  onRefreshSystemInfo,
  onRefreshJellyfin,
  onSyncArr,
  onMarkControl4Scanned,
  onNotify,
}: SettingsIntegrationsProps) {
  const [savingKey, setSavingKey] = useState<string | null>(null);
  const [copiedKey, setCopiedKey] = useState<string | null>(null);

  const updateSetting = async (
    key: keyof RuntimeSettingsRecord,
    patch: Partial<RuntimeSettingsRecord>,
  ) => {
    setSavingKey(key);
    try {
      const next = await patchRuntimeSettings(patch);
      onRuntimeSettingsUpdated(next);
      onNotify('Runtime preference saved', 'success');
    } catch (err) {
      onNotify(err instanceof Error ? err.message : 'Unable to save setting', 'danger');
    } finally {
      setSavingKey(null);
    }
  };

  const copyUrl = async (key: string, value: string) => {
    try {
      await navigator.clipboard.writeText(value);
      setCopiedKey(key);
      window.setTimeout(() => setCopiedKey(null), 1500);
    } catch {
      onNotify('Copy failed; select text manually', 'info');
    }
  };

  const radarr = systemInfo?.integrations.radarr;
  const sonarr = systemInfo?.integrations.sonarr;
  const jellyfin = systemInfo?.integrations.jellyfin;

  return (
    <section aria-label="Settings and Integrations" className="space-y-5 max-w-[960px]">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-[22px] font-semibold tracking-tight text-foreground">
            Settings &amp; Integrations
          </h1>
          <p className="text-[13px] text-muted-foreground mt-0.5">
            Collapsible service connections, webhook URLs, and runtime staging policies.
          </p>
        </div>

        <button
          type="button"
          onClick={onRefreshSystemInfo}
          className="fluent-btn-secondary h-[34px] px-3 text-[12px] font-medium inline-flex items-center gap-1.5 cursor-pointer"
        >
          <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
          <span>Recheck Services</span>
        </button>
      </div>

      {/* Radarr Expander */}
      <FluentExpander
        title="Radarr (Movies)"
        subtitle={radarr?.url_host || 'http://radarr:7878'}
        icon={Webhook}
        defaultOpen={radarr?.status !== 'connected'}
        badge={
          <FluentStatusBadge tone={integrationTone(radarr?.status)}>
            {radarr?.status || 'unconfigured'}
          </FluentStatusBadge>
        }
      >
        <div className="space-y-4">
          <div className="space-y-1.5">
            <div className="text-[12px] text-muted-foreground">Import Webhook URL</div>
            <div className="flex items-center gap-2">
              <code className="fluent-input flex-1 px-2.5 py-1.5 text-[12px] font-mono truncate">
                http://music-curator:3090/api/webhooks/radarr
              </code>
              <button
                type="button"
                onClick={() =>
                  void copyUrl('radarr', 'http://music-curator:3090/api/webhooks/radarr')
                }
                className="fluent-btn-secondary h-[32px] px-3 text-[12px] inline-flex items-center gap-1.5 cursor-pointer"
              >
                {copiedKey === 'radarr' ? (
                  <Check className="h-3.5 w-3.5 text-[var(--fluent-success)]" aria-hidden="true" />
                ) : (
                  <Copy className="h-3.5 w-3.5" aria-hidden="true" />
                )}
                <span>{copiedKey === 'radarr' ? 'Copied' : 'Copy'}</span>
              </button>
            </div>
          </div>

          <FluentToggleSwitch
            checked={Boolean(runtimeSettings?.arr_auto_remux_on_import)}
            disabled={savingKey === 'arr_auto_remux_on_import'}
            onChange={(next) =>
              void updateSetting('arr_auto_remux_on_import', {arr_auto_remux_on_import: next})
            }
            label="Auto-Remux Audio on Import"
            description="Queue Roku audio remux automatically when Radarr/Sonarr fires On Download."
          />

          <div className="flex items-center justify-end">
            <button
              type="button"
              onClick={onSyncArr}
              className="fluent-btn-secondary h-[32px] px-3 text-[12px] font-medium cursor-pointer"
            >
              Sync Radarr &amp; Sonarr Now
            </button>
          </div>
        </div>
      </FluentExpander>

      {/* Sonarr Expander */}
      <FluentExpander
        title="Sonarr (TV Series)"
        subtitle={sonarr?.url_host || 'http://sonarr:8989'}
        icon={Webhook}
        defaultOpen={false}
        badge={
          <FluentStatusBadge tone={integrationTone(sonarr?.status)}>
            {sonarr?.status || 'unconfigured'}
          </FluentStatusBadge>
        }
      >
        <div className="space-y-3">
          <div className="space-y-1.5">
            <div className="text-[12px] text-muted-foreground">Import Webhook URL</div>
            <div className="flex items-center gap-2">
              <code className="fluent-input flex-1 px-2.5 py-1.5 text-[12px] font-mono truncate">
                http://music-curator:3090/api/webhooks/sonarr
              </code>
              <button
                type="button"
                onClick={() =>
                  void copyUrl('sonarr', 'http://music-curator:3090/api/webhooks/sonarr')
                }
                className="fluent-btn-secondary h-[32px] px-3 text-[12px] inline-flex items-center gap-1.5 cursor-pointer"
              >
                {copiedKey === 'sonarr' ? (
                  <Check className="h-3.5 w-3.5 text-[var(--fluent-success)]" aria-hidden="true" />
                ) : (
                  <Copy className="h-3.5 w-3.5" aria-hidden="true" />
                )}
                <span>{copiedKey === 'sonarr' ? 'Copied' : 'Copy'}</span>
              </button>
            </div>
          </div>
          <p className="text-[12px] text-muted-foreground">
            Authoritative series origin language and TVDB identifiers protect foreign-language episodes automatically.
          </p>
        </div>
      </FluentExpander>

      {/* Jellyfin Expander */}
      <FluentExpander
        title="Jellyfin Media Server"
        subtitle={jellyfin?.url_host || 'http://jellyfin:8096'}
        icon={Server}
        defaultOpen={false}
        badge={
          <FluentStatusBadge tone={integrationTone(jellyfin?.status)}>
            {jellyfin?.status || 'unconfigured'}
          </FluentStatusBadge>
        }
      >
        <div className="space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-2 text-[12px]">
            <span className="text-muted-foreground">Music Library ID</span>
            <code className="fluent-tabular text-foreground">
              {jellyfin?.music_library_id || 'Configured via JELLYFIN_MUSIC_LIB_ID'}
            </code>
          </div>
          <div className="flex flex-wrap items-center gap-2 pt-1">
            <button
              type="button"
              onClick={() => onRefreshJellyfin('music')}
              className="fluent-btn-secondary h-[32px] px-3 text-[12px] font-medium cursor-pointer"
            >
              Refresh Music Library
            </button>
            <button
              type="button"
              onClick={() => onRefreshJellyfin('video')}
              className="fluent-btn-secondary h-[32px] px-3 text-[12px] font-medium cursor-pointer"
            >
              Refresh Movies &amp; TV
            </button>
          </div>
        </div>
      </FluentExpander>

      {/* Control4 SMB Expander */}
      <FluentExpander
        title="Control4 SMB Music Share"
        subtitle="ID3v2.3 compatibility & manual SMB rescan reminder"
        icon={Radio}
        defaultOpen={false}
        badge={
          <FluentStatusBadge tone={syncStatus?.control4_dirty ? 'warning' : 'success'}>
            {syncStatus?.control4_dirty
              ? `${syncStatus.control4_dirty_count || 1} pending`
              : 'Synced'}
          </FluentStatusBadge>
        }
      >
        <div className="flex flex-wrap items-center justify-between gap-3">
          <p className="text-[12px] text-muted-foreground max-w-[54ch]">
            Rebuilds MM_Clean_Music.c4p from Sincavage_Greenville.c4p + Media Medic tags and clears the pending counter automatically.
          </p>
          <button
            type="button"
            onClick={onMarkControl4Scanned}
            className="fluent-btn-secondary h-[32px] px-3 text-[12px] font-medium cursor-pointer"
          >
            Rebuild Control4 Music DB
          </button>
        </div>
      </FluentExpander>

      {/* Staging & Transcode Policy Expander */}
      <FluentExpander
        title="Staging, HTPC Lossless & Metadata Policy"
        subtitle="Disk headroom guardrails, default audio preferences, and external lookup toggles"
        icon={Sliders}
        defaultOpen={true}
        badge={
          <FluentStatusBadge tone="info">
            <HardDrive className="h-3 w-3" aria-hidden="true" />
            <span>{runtimeSettings?.always_use_staging === false ? 'In-Place' : '/staging'}</span>
          </FluentStatusBadge>
        }
      >
        <div className="space-y-4">
          <FluentToggleSwitch
            checked={runtimeSettings?.always_use_staging !== false}
            disabled={savingKey === 'always_use_staging'}
            onChange={(next) =>
              void updateSetting('always_use_staging', {always_use_staging: next})
            }
            label="Always Route Remuxes Through /staging"
            description="Writes temp outputs and .orig backups to C:\Temp (/staging) before atomic swap."
          />
          <div className="border-t border-border pt-3">
            <FluentToggleSwitch
              checked={Boolean(runtimeSettings?.keep_lossless_audio_default)}
              disabled={savingKey === 'keep_lossless_audio_default'}
              onChange={(next) =>
                void updateSetting('keep_lossless_audio_default', {
                  keep_lossless_audio_default: next,
                })
              }
              label="Preserve Lossless Audio for HTPC by Default"
              description="Keep TrueHD / DTS-HD MA alongside Roku-compatible AC3 5.1 + AAC 2.0."
            />
          </div>
          <div className="border-t border-border pt-3">
            <FluentToggleSwitch
              checked={(runtimeSettings?.foreign_default_audio ?? 'original') === 'original'}
              disabled={savingKey === 'foreign_default_audio'}
              onChange={(next) =>
                void updateSetting('foreign_default_audio', {
                  foreign_default_audio: next ? 'original' : 'english',
                })
              }
              label="Prefer Original Language Audio on Foreign Films"
              description="Sets the film's native language as the default track instead of English dubs."
            />
          </div>
          <div className="border-t border-border pt-3">
            <FluentToggleSwitch
              checked={Boolean(runtimeSettings?.external_enrichment_default)}
              disabled={savingKey === 'external_enrichment_default'}
              onChange={(next) =>
                void updateSetting('external_enrichment_default', {
                  external_enrichment_default: next,
                })
              }
              label="Enable External MusicBrainz / AcoustID Enrichment"
              description="Off by default so local folder sovereignty remains authoritative."
            />
          </div>
        </div>
      </FluentExpander>
    </section>
  );
}
