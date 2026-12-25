import type {Express, Request, Response} from 'express';
import fs from 'node:fs';
import path from 'node:path';
import type {Pass4VideoStore} from './server-mm-pass4';

type PreviewJobStatus =
  | 'queued'
  | 'running'
  | 'completed'
  | 'failed'
  | 'cancelled'
  | 'rolled_back';

interface PreviewVideoJob {
  id: number;
  video_file_id: number;
  video_title: string | null;
  library_type: 'movie' | 'tv' | null;
  origin_lang: string | null;
  is_foreign_film: boolean;
  job_type: string;
  status: PreviewJobStatus;
  stage: string;
  source_path: string | null;
  target_output_path: string | null;
  staging_temp_path: string | null;
  backup_path: string | null;
  backup_size_bytes: number | null;
  backup_deleted_at: string | null;
  backup_exists: boolean;
  used_staging: boolean;
  allow_video_transcode: boolean;
  hw_accel: string;
  keep_lossless: boolean;
  foreign_default_audio: string;
  progress_pct: number;
  fps: number | null;
  speed: string | null;
  eta_sec: number | null;
  eta_seconds: number | null;
  total_size_bytes: number | null;
  output_size_bytes: number | null;
  jellyfin_notified: boolean;
  arr_notified: boolean;
  notify_details: Record<string, unknown>;
  error_message: string | null;
  ffmpeg_cmd: string[];
  plan: Record<string, unknown>;
  created_at: string;
  started_at: string | null;
  completed_at: string | null;
  rolled_back_at: string | null;
  can_cancel: boolean;
  can_rollback: boolean;
  can_delete_backup: boolean;
}

function resolveTargetOutput(sourcePath: string): string {
  const ext = path.extname(sourcePath).toLowerCase();
  if (ext === '.mkv' || ext === '.mp4') return sourcePath;
  return `${sourcePath.slice(0, sourcePath.length - ext.length)}.mkv`;
}

function syncCapabilities(job: PreviewVideoJob): PreviewVideoJob {
  job.can_cancel = job.status === 'queued' || job.status === 'running';
  job.can_rollback = job.status === 'completed' && job.backup_exists;
  job.can_delete_backup = job.status === 'completed' && job.backup_exists;
  return job;
}

export function registerMmPass5Routes(app: Express, pass4Store: Pass4VideoStore): void {
  let nextJobId = 1;
  const jobs = new Map<number, PreviewVideoJob>();

  app.post('/api/video/jobs', (req: Request, res: Response) => {
    const body = (req.body || {}) as Record<string, unknown>;
    const rawIds: number[] = [];
    if (Array.isArray(body.video_file_ids)) {
      for (const v of body.video_file_ids) {
        const num = Number(v);
        if (Number.isInteger(num) && num > 0 && !rawIds.includes(num)) {
          rawIds.push(num);
        }
      }
    }
    if (body.video_file_id !== undefined) {
      const num = Number(body.video_file_id);
      if (Number.isInteger(num) && num > 0 && !rawIds.includes(num)) {
        rawIds.push(num);
      }
    }

    if (rawIds.length === 0) {
      res.status(400).json({detail: 'Provide at least one video_file_id'});
      return;
    }

    const allowTranscode = Boolean(body.allow_video_transcode);
    const hwAccel =
      body.hw_accel === 'nvenc' || body.hw_accel === 'qsv' ? String(body.hw_accel) : 'cpu';
    const keepLossless =
      typeof body.keep_lossless === 'boolean' ? body.keep_lossless : undefined;
    const defaultAudio =
      body.foreign_default_audio === 'original' || body.foreign_default_audio === 'english'
        ? body.foreign_default_audio
        : undefined;

    const alwaysStaging = (process.env.ALWAYS_USE_STAGING || 'true').toLowerCase() !== 'false';
    const stagingRoot = process.env.STAGING_ROOT || '/staging';
    const created: PreviewVideoJob[] = [];
    const skipped: Array<Record<string, unknown>> = [];

    for (const vid of rawIds) {
      const video = pass4Store.getVideo(vid);
      if (!video) {
        res.status(404).json({detail: `Video file id=${vid} not found`});
        return;
      }
      const plan = pass4Store.getPlan(vid, {keepLossless, defaultAudio});
      if (!plan) {
        res.status(404).json({detail: `Video file id=${vid} not found`});
        return;
      }
      if (plan.roku_status === 'REVIEW_REQUIRED' || plan.origin.review_required) {
        res.status(400).json({
          detail: 'Video is locked in REVIEW_REQUIRED; confirm origin language before enqueueing.',
        });
        return;
      }
      if (plan.video_transcode_needed && !allowTranscode) {
        res.status(400).json({
          detail:
            'Video requires transcoding (VIDEO_TRANSCODE_NEEDED); explicit allow_video_transcode=true opt-in is required.',
        });
        return;
      }

      const existing = Array.from(jobs.values()).find(
        (j) => j.video_file_id === vid && (j.status === 'queued' || j.status === 'running'),
      );
      if (existing) {
        skipped.push({
          video_file_id: vid,
          reason: 'already_queued_or_running',
          existing_job_id: existing.id,
        });
        created.push(syncCapabilities(existing));
        continue;
      }

      const id = nextJobId++;
      const nowIso = new Date().toISOString();
      const targetOutput = resolveTargetOutput(video.file_path);
      const outExt = path.extname(targetOutput) || '.mkv';
      const workPath = alwaysStaging
        ? `${stagingRoot.replace(/\/+$/, '')}/work/${id}.roku${outExt}`
        : path.join(path.dirname(targetOutput), `.${path.parse(targetOutput).name}.mm_tmp_${id}${outExt}`);

      const job: PreviewVideoJob = syncCapabilities({
        id,
        video_file_id: vid,
        video_title: video.title,
        library_type: video.library_type,
        origin_lang: video.origin_lang,
        is_foreign_film: video.is_foreign_film,
        job_type: plan.video_transcode_needed ? 'video_transcode' : 'remux_audio',
        status: 'queued',
        stage: 'queued',
        source_path: video.file_path,
        target_output_path: targetOutput,
        staging_temp_path: workPath,
        backup_path: null,
        backup_size_bytes: null,
        backup_deleted_at: null,
        backup_exists: false,
        used_staging: alwaysStaging,
        allow_video_transcode: allowTranscode,
        hw_accel: hwAccel,
        keep_lossless: Boolean(plan.keep_lossless),
        foreign_default_audio: String(plan.foreign_default_audio || 'original'),
        progress_pct: 0,
        fps: null,
        speed: null,
        eta_sec: null,
        eta_seconds: null,
        total_size_bytes: null,
        output_size_bytes: null,
        jellyfin_notified: false,
        arr_notified: false,
        notify_details: {},
        error_message: null,
        ffmpeg_cmd: [
          'ffmpeg',
          '-hide_banner',
          '-y',
          '-nostats',
          '-loglevel',
          'warning',
          '-progress',
          'pipe:1',
          '-i',
          video.file_path,
          '-map',
          '0:v:0',
          '-c:v',
          plan.video_transcode_needed ? 'libx264' : 'copy',
          '-disposition:v:0',
          'default',
          workPath,
        ],
        plan: plan as unknown as Record<string, unknown>,
        created_at: nowIso,
        started_at: null,
        completed_at: null,
        rolled_back_at: null,
        can_cancel: true,
        can_rollback: false,
        can_delete_backup: false,
      });
      jobs.set(id, job);
      created.push(job);
    }

    res.json({
      enqueued: created.length - skipped.length,
      jobs: created,
      skipped,
    });
  });

  app.get('/api/video/jobs', (req: Request, res: Response) => {
    const statusFilter = String(req.query.status || '').toLowerCase();
    const limit = Math.min(Math.max(Number(req.query.limit || 100), 1), 500);
    const all = Array.from(jobs.values()).map(syncCapabilities);
    const counts: Record<string, number> = {
      queued: 0,
      running: 0,
      completed: 0,
      failed: 0,
      cancelled: 0,
      rolled_back: 0,
    };
    for (const j of all) {
      counts[j.status] = (counts[j.status] || 0) + 1;
    }
    const filtered =
      statusFilter && statusFilter !== 'all'
        ? all.filter((j) => j.status === statusFilter)
        : all;
    filtered.sort((a, b) => b.id - a.id);
    res.json({items: filtered.slice(0, limit), total: filtered.length, counts});
  });

  app.get('/api/video/jobs/:jobId', (req: Request, res: Response) => {
    const job = jobs.get(Number(req.params.jobId));
    if (!job) {
      res.status(404).json({detail: 'Video job not found'});
      return;
    }
    res.json(syncCapabilities(job));
  });

  app.post('/api/video/jobs/:jobId/cancel', (req: Request, res: Response) => {
    const job = jobs.get(Number(req.params.jobId));
    if (!job) {
      res.status(404).json({detail: 'Video job not found'});
      return;
    }
    if (job.status !== 'queued' && job.status !== 'running') {
      res.status(400).json({detail: `Cannot cancel job in status '${job.status}'`});
      return;
    }
    job.status = 'cancelled';
    job.stage = 'cancelled';
    job.error_message = 'Cancelled by user; source file untouched.';
    job.completed_at = new Date().toISOString();
    res.json(syncCapabilities(job));
  });

  app.post('/api/video/jobs/:jobId/rollback', (req: Request, res: Response) => {
    const job = jobs.get(Number(req.params.jobId));
    if (!job) {
      res.status(404).json({detail: 'Video job not found'});
      return;
    }
    if (job.status !== 'completed' || !job.backup_exists || !job.backup_path) {
      res.status(400).json({detail: 'No completed job backup available to roll back'});
      return;
    }
    job.status = 'rolled_back';
    job.stage = 'rolled_back';
    job.rolled_back_at = new Date().toISOString();
    job.backup_exists = false;
    job.backup_path = null;
    res.json({
      ok: true,
      job: syncCapabilities(job),
      restored_path: job.source_path || '',
      restored_size_bytes: job.backup_size_bytes || 0,
      notifications: {jellyfin: {skipped: true}, arr: {}},
    });
  });

  app.delete('/api/video/jobs/:jobId/backup', (req: Request, res: Response) => {
    const job = jobs.get(Number(req.params.jobId));
    if (!job) {
      res.status(404).json({detail: 'Video job not found'});
      return;
    }
    if (job.status === 'queued' || job.status === 'running') {
      res.status(400).json({detail: `Cannot delete backup while job is '${job.status}'`});
      return;
    }
    if (!job.backup_path) {
      res.status(400).json({detail: 'Job has no staging backup to delete'});
      return;
    }
    const stagingBackups = path.resolve(process.env.STAGING_ROOT || '/staging', 'backups');
    const candidate = path.resolve(job.backup_path);
    let reclaimed = job.backup_size_bytes || 0;
    if (candidate.startsWith(`${stagingBackups}${path.sep}`) && fs.existsSync(candidate)) {
      try {
        reclaimed = fs.statSync(candidate).size;
        fs.unlinkSync(candidate);
      } catch {
        // Ignore preview sandbox deletion errors
      }
    }
    const deletedAt = new Date().toISOString();
    job.backup_path = null;
    job.backup_exists = false;
    job.backup_deleted_at = deletedAt;
    syncCapabilities(job);
    res.json({ok: true, job_id: job.id, reclaimed_bytes: reclaimed, deleted_at: deletedAt});
  });
}
