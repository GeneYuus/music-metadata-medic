# MM Pass 5: Lossless Video Remux & Conversion Worker, Staging-Drive Safety & Arr/Jellyfin Rescan

## Objective
Implement the background **FFmpeg Remux & Conversion Engine** (`backend/video_worker.py`) that executes approved (or auto-imported) video plans from Pass 4 with **zero video quality loss** by default (`-c:v copy`), Roku-native 5.1 AC3 + 2.0 AAC audio generation, **staging-drive-first routing by default** (`ALWAYS_USE_STAGING=true` on `/staging` / `C:\Temp\media-medic` so `D:` is never written to until the verified swap), live progress streaming, output integrity verification, 1-click rollback, and automatic **Radarr / Sonarr + Jellyfin post-swap rescans**.

---

## 1. FFmpeg Command Builder (`backend/ffmpeg_planner.py`)

Given a `VideoPlan` from Pass 4, construct deterministic `ffmpeg` arguments via list-based `asyncio.create_subprocess_exec` (never shell strings):

### 1.1 Video Track Policy
- **Default (`REMUX_AUDIO_ONLY`):** `-map 0:v:0 -c:v copy -disposition:v:0 default` (bit-for-bit untouched video; strips embedded `mjpeg`/`png` cover streams and clears bogus `forced=1` flags).
- **Explicit Video Transcode (`VIDEO_TRANSCODE_NEEDED`, opt-in only):** Triggered ONLY when source video codec is unplayable on Roku (`vc1`, `mpeg2video`, `h264` Hi10P, etc.) AND user explicitly confirms `allow_video_transcode=True` (never auto-triggered by webhooks).
  - Target: `libx264 -crf 18 -preset slow -pix_fmt yuv420p -profile:v high -level 4.1` (1080p) or `libx265 -crf 18 -preset medium -pix_fmt yuv420p10le` (4K HDR10 preserving color metadata), with optional NVENC/QSV toggle.

### 1.2 Audio Track Policy (English-Origin & Foreign-Origin)
For each planned output audio track `i` (`0, 1, ...`):
- **5.1 Surround Track (`ac3` / `eac3`):**
  - If source already has a Roku-native `ac3` or `eac3` 5.1 track in that language: `-c:a:{i} copy`.
  - If source only has lossless (`truehd`, `dts-hd ma`, `flac`, `pcm`) or `dts` 5.1 in that language: `-c:a:{i} ac3 -ac:a:{i} 6 -b:a:{i} 640k`.
- **Stereo Track (`aac` 2.0):**
  - If source already has a clean non-commentary `aac` 2.0 track in that language (`>= 128k`): `-c:a:{i} copy`.
  - Otherwise, downmix from the **highest-quality master** in that language (preferring lossless `truehd`/`dts-hd ma` over `ac3`): `-c:a:{i} aac -ac:a:{i} 2 -b:a:{i} 256k`.
- **Metadata & Dispositions:**
  - Set explicit `-metadata:s:a:{i} language=<iso639-2>` and clean human title (e.g. `English 5.1 (AC3)`, `English Stereo (AAC)`, `Japanese 5.1 (AC3)`, `Japanese Stereo (AAC)`).
  - Set `-disposition:a:0 default` and `-disposition:a:{j} 0` for all `j > 0`.
  - On Foreign-Origin titles, Track `0` follows `foreign_default_preference` (`original` [default] or `english_dub`).
- **Optional HTPC Lossless Passthrough Mode:** If `preserve_lossless_for_htpc` is toggled on, append lossless TrueHD/DTS-HD MA as the last track (`disposition=0`) so Roku plays Track 0 (AC3 5.1) while HTPC/Marantz users can pick lossless.

### 1.3 Subtitle Track Policy
- Map approved `subrip`/`webvtt` tracks (`-c:s copy`), setting `language=eng` + clean titles (`English`, `English SDH`, `English Forced`).
- Clear `default` across subs (`-disposition:s 0`) while preserving `forced` on forced subtitle tracks.

---

## 2. Staging-First Config, Free-Space Preflight, Verification & Cross-Drive Swap

1. **Config Addition (`backend/config.py`):**
   - Add `ALWAYS_USE_STAGING = os.getenv("ALWAYS_USE_STAGING", "true").lower() == "true"`.
2. **Preflight Space Check (`shutil.disk_usage`):**
   - Check free space on both target drive (`source.parent`, e.g. `D:`) AND `STAGING_ROOT` (`/staging`, e.g. `C:\Temp\media-medic`).
   - **Default (`ALWAYS_USE_STAGING = True`):** Route **every** video remux's temp output (`/staging/work/<job_id>.roku.mkv`) AND original backup (`/staging/backups/<job_id>/<original_filename>`) to `/staging` regardless of file size, so `D:` is never written to while `ffmpeg` runs. Require `staging_free >= 2.1 * source_size`; otherwise abort before starting `ffmpeg` with `INSUFFICIENT_DISK_SPACE`.
   - **Opt-Out (`ALWAYS_USE_STAGING = False`):** Write temp output beside `source` only when `target_drive_free >= 1.15 * source_size`; otherwise auto-route both temp output and backup to `/staging` (requiring `staging_free >= 2.1 * source_size`).
3. **Post-FFmpeg Integrity Verification (Mandatory Before Swap):**
   - Assert `exit_code == 0`, output size `> 0.10 * source_size`, `abs(out_duration - src_duration) <= 1.5s`, output video stream count `== 1`, and output audio stream count `== len(planned_audio_tracks)`.
   - **Foreign-Film Guard:** If `is_foreign_film == True`, assert at least one output audio stream has `language == origin_lang`. If violated, abort swap and fail the job.
4. **Safe Cross-Drive Swap (`EXDEV`-Safe):**
   - **Step A:** Move original `source` off `D:` → `/staging/backups/<job_id>/<original_filename>` **first** (frees the original file's space on `D:` before writing the new file back).
   - **Step B:** Move verified temp output from `/staging/work/<job_id>.roku.mkv` → `source` path on `D:` (using `shutil.move` / cross-device copy-to-temp-then-atomic-rename; on any I/O failure, remove partial file on `D:` and restore backup from `/staging/backups/<job_id>/`).
   - **Step C:** Record `backup_path`, `backup_size_bytes`, and `used_staging=True` in `video_jobs`.
5. **Post-Swap Notifications (Jellyfin + Radarr/Sonarr):**
   - **Jellyfin:** Trigger targeted refresh (`POST /Items/{item_id}/Refresh?MetadataRefreshMode=Default&ReplaceAllMetadata=false`) so Jellyfin indexes the new Roku-native tracks immediately.
   - **Radarr / Sonarr:** If `radarr_movie_id` or `sonarr_series_id` is linked, call:
     - Radarr: `POST {RADARR_URL}/api/v3/command` with `{"name": "RescanMovie", "movieId": radarr_movie_id}`
     - Sonarr: `POST {SONARR_URL}/api/v3/command` with `{"name": "RescanSeries", "seriesId": sonarr_series_id}`
     - This updates Radarr/Sonarr's MediaInfo cleanly **without** re-triggering an infinite import webhook loop (MM ignores `Rename`/unchanged-hash events and tracks `last_swapped_mtime`).

---

## 3. Live Progress Worker & Job Queue (`backend/video_worker.py`)

- Single concurrent heavy `ffmpeg` worker (`VIDEO_MAX_CONCURRENCY = 1`) to avoid disk I/O contention.
- Parse `ffmpeg -progress pipe:1 -nostats -loglevel warning` (`out_time_us`, `fps`, `speed`, `total_size`) into `video_jobs` every 1 second to expose `progress_pct`, `eta_sec`, and `stage` (`remuxing` | `verifying` | `swapping` | `notifying` | `done`).
- Graceful cancellation (`POST /api/video/jobs/{job_id}/cancel`) terminates `ffmpeg`, removes temp file from `/staging/work/`, and leaves source untouched.

---

## 4. Pass 5 API Routes & Verification Checklist
- `POST /api/video/jobs` → enqueues approved `video_file_id`s with immediate disk-space preflight.
- `GET /api/video/jobs` → lists queued, active (with live `fps`, `speed`, `progress_pct`, `eta_sec`, `stage`), completed, and failed jobs.
- `POST /api/video/jobs/{job_id}/cancel` → cancels active/queued job safely.
- `POST /api/video/jobs/{job_id}/rollback` → restores original from `/staging/backups/<job_id>/` back to `D:` and notifies Jellyfin + Radarr/Sonarr.
- `DELETE /api/video/jobs/{job_id}/backup` → deletes verified `.orig` backup from `/staging` to reclaim disk space.

### Verification Tests
- Verify synthetic multi-track MKV remux preserves video bit-for-bit (`-c:v copy`), strips MJPEG/PGS, passes foreign-film language guard, triggers mocked Radarr `RescanMovie` + Jellyfin refresh without webhook loop, and rolls back cleanly.
- Verify `ALWAYS_USE_STAGING=True` (default) routes even small files to `/staging/work/`, moves the original off `D:` to `/staging/backups/` before moving the verified output back onto `D:`, and aborts cleanly with `INSUFFICIENT_DISK_SPACE` if `/staging` has `< 2.1 * source_size`.
