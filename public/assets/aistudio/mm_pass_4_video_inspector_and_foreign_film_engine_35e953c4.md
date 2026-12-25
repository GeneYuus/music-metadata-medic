# MM Pass 4: Video Compatibility Inspector, Radarr/Sonarr Integration & Auto Foreign-Film Engine

## Objective
Build the **Movies & TV** inspection, **Radarr + Sonarr live integration**, and **Auto Foreign-Film Protection Engine** (`backend/arr_client.py`, `backend/video_auditor.py`, `backend/foreign_detector.py`). Media Medic automatically pulls authoritative metadata (`originalLanguage`, `originalTitle`, `tmdbId`/`tvdbId`, file paths) from Radarr and Sonarr on import and on library sync, probes every video via `ffprobe`, flags Roku Direct Play blockers, and guarantees foreign-language films and shows **never lose their original-language audio** while keeping English dubs and English subtitles.

---

## 1. Radarr & Sonarr Integration (`backend/arr_client.py`)

### 1.1 Live Import Webhooks (Zero-Touch Automation)
Expose dedicated webhook endpoints configured once in Radarr (`Settings → Connect → Webhook`) and Sonarr (`Settings → Connect → Webhook`) on **On Import** and **On Upgrade**:
- `POST /api/webhooks/radarr`:
  - Accepts `Test` (returns `200 OK`), `Download` (Import/Upgrade), and `Rename`.
  - Extracts `movie.id`, `movie.tmdbId`, `movie.title`, `movie.year`, `movie.originalLanguage.name`, `movieFile.path` (translating Radarr's container path to MM's `/media/movies/...` via configurable path-prefix map).
  - Immediately runs `ffprobe` + Foreign-Film Protection + Roku Compatibility Plan on the newly imported file and persists to SQLite + `arr_webhook_events`.
  - If `ARR_AUTO_REMUX_ON_IMPORT == True` AND `roku_status == "REMUX_AUDIO_ONLY"` AND `origin_confidence >= 0.95` (never auto-transcodes video, never touches low-confidence files), automatically enqueues the lossless remux job in Pass 5!
- `POST /api/webhooks/sonarr`:
  - Accepts `Test`, `Download` (Import/Upgrade), and `Rename`.
  - Extracts `series.id`, `series.tvdbId`, `series.title`, `series.originalLanguage.name`, `episodes[]`, and `episodeFile.path` (mapped to `/media/tv/...`).
  - Immediately probes, plans, and optionally auto-enqueues lossless audio-only remuxes on import.

### 1.2 Full-Library Local API Sync (`POST /api/arr/sync`)
Pulls authoritative metadata for all existing movies and shows directly over the local Docker network (zero external API keys required):
- **Radarr:** `GET {RADARR_URL}/api/v3/movie` (`X-Api-Key: {RADARR_API_KEY}`) → maps every `movieFile.path` to `radarr_movie_id`, `tmdb_id`, `title`, `year`, `originalLanguage.name` (converted to ISO 639-2, e.g. `Japanese` → `jpn`, `Korean` → `kor`, `English` → `eng`), and `originalTitle`.
- **Sonarr:** `GET {SONARR_URL}/api/v3/series` + `GET {SONARR_URL}/api/v3/episodefile?seriesId={id}` → maps every episode file to `sonarr_series_id`, `sonarr_episode_file_id`, `tvdb_id`, `series.title`, and `series.originalLanguage.name`.
- **Path Mapping Helper:** Normalizes container path prefixes (e.g., Radarr `/movies/...` or `/data/media/movies/...` → MM `/media/movies/...`) cleanly via `ARR_PATH_MAPS`.

---

## 2. Video Library Scanner & SQLite Schema (`backend/video_auditor.py`)

Scan `/media/movies` and `/media/tv` for `.mkv`, `.mp4`, `.m4v`, `.avi`, `.ts` (skipping `/staging`, `_orig`, and `._*`). Use `ffprobe -v error -print_format json -show_format -show_streams` and cache by `(file_path, mtime_ns, size_bytes)`.

### SQLite Tables
- `video_files`: `id`, `file_path`, `library_type` (`movie`/`tv`), `title`, `year`, `size_bytes`, `duration_sec`, `container`, `overall_bitrate`, `radarr_movie_id`, `sonarr_series_id`, `sonarr_episode_file_id`, `tmdb_id`, `tvdb_id`, `arr_original_language`, `arr_original_title`, `origin_lang` (ISO 639-2), `origin_confidence` (`0.0–1.0`), `origin_source` (`radarr`, `sonarr`, `jellyfin_api`, `nfo`, `stream_heuristic`, `user_override`), `is_foreign_film` (`0`/`1`), `roku_status` (`DIRECT_PLAY_READY`, `REMUX_AUDIO_ONLY`, `VIDEO_TRANSCODE_NEEDED`, `REVIEW_REQUIRED`), `last_probed_at`.
- `video_streams`: `id`, `video_file_id`, `stream_index`, `codec_type`, `codec_name`, `profile`, `pix_fmt`, `width`, `height`, `level`, `color_transfer`, `color_primaries`, `channels`, `channel_layout`, `bitrate`, `language`, `title`, `is_default`, `is_forced`, `is_commentary`.
- `video_audit_findings`: `id`, `video_file_id`, `code`, `severity`, `summary`, `recommended_action`.
- `arr_webhook_events`: `id`, `source` (`radarr`/`sonarr`), `event_type`, `title`, `file_path`, `origin_lang`, `action_taken`, `received_at`.

---

## 3. Roku Direct Play Compatibility Matrix

| Stream Type | Roku-Native (Direct Play) | Flagged Blocker / Warning | Action |
| :--- | :--- | :--- | :--- |
| **Video (`0:v:0`)** | `h264` (8-bit `yuv420p`, `<= L5.1`), `hevc` (`Main`/`Main 10` `yuv420p10le`, `<= L5.1`, SDR/HDR10) | `vc1`, `mpeg2video`, `h264` 10-bit (`Hi10P`), `msmpeg4`, `divx`/`xvid`, Dolby Vision Profile 7 without HDR10 base fallback | If Roku-native: **`-c:v copy`** (zero loss). If unplayable: `VIDEO_TRANSCODE_NEEDED` (explicit user opt-in required in Pass 5). |
| **Extra Video / Cover Art** | Single primary video stream | Embedded `mjpeg`/`png` cover stream (e.g. `Elf.mkv` stream `#50`) or `forced=1` on video stream | Strip via `-map 0:v:0` and normalize `-disposition:v:0 default`. |
| **Bitrate Warning** | `<= 65 Mbps` | `> 75 Mbps` (e.g. 85 Mbps UHD Remux) | Surface non-blocking badge: `HIGH_BITRATE_ETHERNET_WARN` (5 GHz Wi-Fi recommended over 100 Mbps Roku Ethernet). |
| **Audio** | `ac3` (DD 5.1/2.0), `eac3` (DD+ 5.1/2.0), `aac` (2.0/5.1) | `dts`, `dts-hd ma`, `truehd`, `pcm_*`, `flac`, `opus` as default or only track; missing **5.1** or missing **Stereo (2.0)** | Copy native `ac3`/`eac3` 5.1 or convert lossless master → `ac3` 5.1 `640k`; generate `aac` 2.0 `256k` stereo downmix from highest-quality master if missing. |
| **Subtitles** | `subrip` (SRT), `webvtt` | `hdmv_pgs_subtitle` (PGS), `dvd_subtitle` (VOBSUB), `ass`/`ssa` | Keep English SRT + English SDH SRT + Forced SRT; strip foreign/PGS bloat (warn if English exists *only* as PGS). |

---

## 4. Auto Foreign-Film & Original-Language Protection Engine (`backend/foreign_detector.py`)

**Core Rule:** Never strip a foreign film's original-language audio track. Always preserve **Original Language** + **English Dub (if present)** + **English Subtitles**.

### 4.1 Multi-Signal Origin Classifier (Priority Order)
1. **Radarr / Sonarr `originalLanguage` (Highest Authority, Confidence `1.00`):**
   - Directly authoritative from local Radarr/Sonarr API or import webhook (`origin_source = "radarr"` / `"sonarr"`). Eliminates guesswork for 99%+ of movies and TV shows.
2. **Jellyfin API / Local `.nfo` Fallback (Confidence `0.95`):**
   - Used for manual/untracked files not in Radarr/Sonarr (`ProductionLocations`, `OriginalTitle`).
3. **Embedded Stream Forensics Fallback (Confidence `0.70–0.90`):**
   - Non-English lossless master (`truehd`/`dts-hd ma`/`flac`) vs. lossy English dub, non-English `audio[0]` `default=1`, or filename cues (`DUAL`, `JPN`, `ITA`, `KOR`, `ANIME`).

### 4.2 Track Preservation Policy (By Classification)

| Classification | Kept Audio Tracks | Kept Subtitles | Safety Lock |
| :--- | :--- | :--- | :--- |
| **English-Origin** (`origin_lang == "eng"`, `confidence >= 0.80`) | 1. **English 5.1** (`ac3`/`eac3`, default)<br>2. **English Stereo** (`aac` 2.0 `256k`, downmixed from master if missing)<br>*(Optional toggle: keep lossless DTS-HD MA / TrueHD as track 3 for HTPC)* | English SRT + English SDH SRT + English Forced SRT | Auto-plan & optional auto-remux on import eligible. |
| **Foreign-Origin** (`origin_lang != "eng"`, `confidence >= 0.80`) | 1. **Original-Language 5.1** (`ac3`/`eac3` copy or lossless → `ac3` `640k`)<br>2. **Original-Language Stereo** (`aac` 2.0 `256k`)<br>3. **English Dub 5.1** (`ac3`/`eac3`, if present in source)<br>4. **English Dub Stereo** (`aac` 2.0 `256k`, if English dub present)<br>*(User setting chooses default track: `Original Language` [default] or `English Dub`)* | English SRT + English Forced SRT + English SDH SRT *(never stripped)* | **Protected:** Original-language audio locked `KEEP`. |
| **Uncertain / Low-Confidence** (`confidence < 0.80` or `und` tags with no Radarr/Sonarr match) | **All non-commentary tracks preserved by default** | All English + `und` SRT tracks | **FAIL-SAFE LOCK (`REVIEW_REQUIRED`):** Blocks auto-strip until user confirms origin language. |

---

## 5. Pass 4 API Routes & Verification Checklist
- `POST /api/webhooks/radarr` & `POST /api/webhooks/sonarr` → live import intake webhooks.
- `POST /api/arr/sync` → pulls full Movie + Series metadata from local Radarr & Sonarr into SQLite.
- `GET /api/arr/events` → returns recent webhook intake log.
- `POST /api/video/scan` → probes `/media/movies` and `/media/tv`, merges Radarr/Sonarr metadata, runs Roku matrix + Foreign-Film Detector.
- `GET /api/video/library?status=...&foreign=...&library=movie|tv` → returns video catalog with compatibility badges, origin language, and Radarr/Sonarr link status.
- `GET /api/video/{id}/plan` → returns exact before/after stream plan + disk-space preflight.
- `PATCH /api/video/{id}/origin` → manual origin override.

### Verification Tests
- Simulate Radarr `Download` webhook for a Japanese film (`originalLanguage: "Japanese"`): verify `origin_lang="jpn"`, `origin_confidence=1.0`, `is_foreign_film=True`, and plan keeps Japanese 5.1 + Japanese 2.0 + English Dub 5.1 + English Dub 2.0 + English SRT.
- Simulate Radarr `Download` webhook for `Elf` (`originalLanguage: "English"`): verify `origin_lang="eng"`, `origin_confidence=1.0`, strips foreign dubs/MJPEG/PGS, keeps untouched 4K HDR10 video + English AC3 5.1 + English AAC 2.0 + English SRTs.
- Test untracked file with `und` audio tags: verify `REVIEW_REQUIRED` fail-safe lock.
