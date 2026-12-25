# MM Pass 1: Media Medic (MM) Hub Rebrand, Multi-Media Runtime & Music Folder Sovereignty

## Objective
Rebrand the existing `music-metadata-medic` (MMM) application into **MM — Media Medic**, an all-in-one local media organization and conversion hub for **Music**, **Movies**, and **TV** targeting **Jellyfin 12+**, **Control4 SMB** (`\\192.168.10.178\Music`), **Roku** clients, and live **Radarr + Sonarr** import integration. Establish the shared Docker/config/SQLite WAL foundation and implement **Folder-First Sovereignty** for the Music subsystem.

## Hard Invariants (Never Violate)
1. **Brand Identity:** All user-facing titles, headers, API metadata, Docker labels, and docs use **MM** / **Media Medic** (never MMM or Music Metadata Medic).
2. **Zero Destructive Defaults:** Never delete or overwrite source media files automatically. `relocate_files` defaults to `false`; external internet enrichment (`MusicBrainz`, `AcoustID`) is strictly opt-in (`false` by default). Local LAN/Docker **Radarr** and **Sonarr** metadata sync is first-class and enabled when API keys are configured.
3. **Jellyfin Safety:** Never stop, recreate, or directly edit `D:\Jellyserve\Jellyfin\config` (`system.xml`, `jellyfin.db`). All Jellyfin reads and refreshes happen exclusively over Jellyfin's HTTP REST API (`Authorization: MediaBrowser Token="..."`).
4. **Folder Sovereignty (Music):** The current directory hierarchy and folder naming under `/media/music` is the **sovereign source of truth** for album boundaries. Embedded tags and external lookups are strictly secondary.

---

## 1. Infrastructure & Container Upgrade (`Dockerfile`, `docker-compose.yml`, `backend/config.py`)

### 1.1 Bundled Media Binaries
Update `Dockerfile` so the container ships with:
- `ffmpeg` and `ffprobe` (with `aac`, `ac3`, `eac3`, `dts`, `truehd`, `libopus` decode + `ac3`/`eac3`/`aac`/`libx264`/`libx265` encode).
- `mutagen`, `aiosqlite`, `fastapi`, `uvicorn`, `httpx`, `pydantic>=2`.

### 1.2 Unified Volume Mounts & Environment Variables
Support backwards-compatible env vars while introducing unified MM mounts on the shared Jellyserve Docker network (so `http://radarr:7878`, `http://sonarr:8989`, and `http://jellyfin:8096` resolve directly):

| Container Path | Host Path (Windows `media-server`) | Mode | Purpose |
| :--- | :--- | :--- | :--- |
| `/media/music` (alias `/music/jellyfin`) | `D:/Jellymedia/Music` | `rw` | Music library (Jellyfin + Control4 SMB) |
| `/media/movies` | `D:/Jellymedia/Movies` | `rw` | Movies library (Jellyfin + Radarr + Roku Direct Play) |
| `/media/tv` | `D:/Jellymedia/TV` | `rw` | TV Shows library (Jellyfin + Sonarr + Roku Direct Play) |
| `/staging` | `C:/Temp/media-medic` | `rw` | High-headroom temp remux & `.orig` rollback storage |
| `/data` | `media_medic_data` (or existing `music_curator_data`) | `rw` | Persistent SQLite DB (`/data/media_medic.db`, auto-migrating `/data/music_curator.db` if present) |

Required `backend/config.py` settings:
- `APP_NAME = "Media Medic"` / `APP_SHORT = "MM"`
- `MUSIC_ROOT = Path(os.getenv("MUSIC_ROOT", "/media/music"))` (fallback to `/music/jellyfin`)
- `MOVIES_ROOT = Path(os.getenv("MOVIES_ROOT", "/media/movies"))`
- `TV_ROOT = Path(os.getenv("TV_ROOT", "/media/tv"))`
- `STAGING_ROOT = Path(os.getenv("STAGING_ROOT", "/staging"))`
- `JELLYFIN_URL`, `JELLYFIN_API_KEY`, `JELLYFIN_MUSIC_LIB_ID = "7e64e319657a9516ec78490da03edccb"`
- `RADARR_URL = os.getenv("RADARR_URL", "http://radarr:7878")`, `RADARR_API_KEY = os.getenv("RADARR_API_KEY", "")`
- `SONARR_URL = os.getenv("SONARR_URL", "http://sonarr:8989")`, `SONARR_API_KEY = os.getenv("SONARR_API_KEY", "")`
- `ARR_WEBHOOK_SECRET = os.getenv("ARR_WEBHOOK_SECRET", "")` (optional shared header token for Radarr/Sonarr webhooks)
- `ARR_AUTO_REMUX_ON_IMPORT = False` (defaults to `false` = auto-inspect + auto-plan on import, opt-in toggle to auto-enqueue lossless audio-only remuxes when origin confidence is `1.0`)
- `RELOCATE_FILES_DEFAULT = False`
- `EXTERNAL_ENRICHMENT_DEFAULT = False`
- `MIN_FREE_SPACE_MULTIPLIER = 1.15`

---

## 2. Shared SQLite Foundation (`backend/db.py`)
Configure SQLite on every connection:
- `PRAGMA journal_mode=WAL;`
- `PRAGMA busy_timeout=15000;`
- `PRAGMA foreign_keys=ON;`
- Use `BEGIN IMMEDIATE` for all write transactions and chunk `IN (...)` queries at 400 IDs max.

Create versioned migrations (`schema_migrations`) supporting Music (Passes 1–3) and Video + Radarr/Sonarr (Passes 4–5):
- `music_folders`, `music_tracks`, `music_audit_findings`, `music_rollback_batches`, `music_rollback_items`
- `video_files` (includes `radarr_movie_id`, `sonarr_series_id`, `sonarr_episode_file_id`, `tmdb_id`, `tvdb_id`, `arr_original_language`, `arr_original_title`, `arr_synced_at`)
- `video_streams`, `video_audit_findings`, `video_jobs`, `arr_webhook_events`
- `sync_state` (Jellyfin refresh timestamps, Radarr/Sonarr connectivity + last sync, Control4 SMB dirty flag).

---

## 3. Music Folder Role Taxonomy (`backend/folder_classifier.py`)

Every directory under `MUSIC_ROOT` is classified into one deterministic `FolderRole` enum before any metadata proposal is generated:

| `FolderRole` | Detection Criteria | Sovereignty Rule |
| :--- | :--- | :--- |
| `ROOT_CONTAINER` | `MUSIC_ROOT` itself | Never treated as an album or artist. |
| `ARTIST_CONTAINER` | Contains child `ALBUM_ROOT` or `BOX_SET_ROOT` dirs and zero (or stray) audio files | Provides canonical `album_artist` fallback to children. |
| `BOX_SET_ROOT` | Contains `>= 2` `DISC_SUBFOLDER` children (`Disc N`, `CD N`, `Side A/B`, `Plate A/B`) OR explicit box-set markers (`Complete ... Recordings`, `Box Set`, `Anthology`) | **Unified `single_cluster` by default.** All discs share one canonical `album` and `album_artist`. Never split discs into separate albums unless user explicitly overrides. |
| `DISC_SUBFOLDER` | Direct child matching `^(Disc|CD|Disk|Volume|Vol\.?|Plate)\s*(\d+|[A-Z])\b` | Inherits `album` and `album_artist` from parent `BOX_SET_ROOT` or `ALBUM_ROOT`; supplies `disc_no`. |
| `ALBUM_ROOT` | Leaf directory containing audio files (not a dump container) | **Atomic album unit.** All tracks inside share one `album` and one `album_artist`. |
| `DUMP_OR_SINGLES_CONTAINER` | Folder name matches `(singles|randoms|loose|unsorted|og files|bounced|demos)` OR contains `>= 5` loose audio files with `>= 4` distinct unrelated artists/catalog IDs | Treated as a non-cohesive container; each subfolder inside is evaluated as its own `ALBUM_ROOT`, and loose files are flagged in Pass 2 Auditor. |

---

## 4. Folder-Name Sovereignty Parser (`backend/folder_parser.py`)

Implement a pure, unit-tested parser `parse_folder_metadata(rel_path: Path, role: FolderRole) -> ParsedFolderMeta` that extracts clean `artist`, `album`, `year`, and `catalog_id` while stripping technical/release noise:

1. **Strip catalog prefixes** (saving them to `catalog_id`, never leaving them in `album_artist`):
   - `^\([A-Z]{2,6}\s*\d+[A-Z]?\)\s*-?\s*` (e.g. `(GLR001)`, `(GLR035) -`, `(GLR038) -`)
   - `^\[[A-Z]{2,6}\s*\d+[A-Z]?\]\s*-?\s*` (e.g. `[GLR047]`, `[GLRMA004]`, `[AG 001]`, `[LGR 005]`)
   - `^HDTT\d+\s+`
2. **Strip leading release dates** (saving `year`, never leaving dates as `album_artist`):
   - `^(\d{4})[.\-]\d{2}[.\-]\d{2}\s*-\s*` (e.g. `1977.12.06 -`, `2005-03-29 -`)
   - `^(\d{4})\s*-\s*` (e.g. `1969 - Bridget St. John - Ask Me No Questions`)
3. **Strip format/rip suffixes** from `album` title:
   - `\[(FLAC|VINYL-FLAC|WEB-FLAC|CD-FLAC.*?|DSF|SACD.*?|24-\d+)\]`
   - `\((DVD-A.*?|SACD.*?|SA-CD.*?|AIRAC-\d+|Remastered\s*\d{4}|Lossless|OFFICIAL)\)`
   - `-DSF-\d+k-\d+b$`, `-FLAC-\d+k-\d+b$`, `HDTracks\s*\d+-\d+`
4. **Normalize separators:** Normalize Unicode en/em dashes (`–`, `—`) and zero-width marks (`\u200e`) to standard ASCII hyphens before splitting `Artist - Album`. Never split band names containing `&` or commas (`Speed, Glue & Shinki`, `Bukem & The Peshay`, `Aquarius & Tayla`).
5. **Reconcile with parent `ARTIST_CONTAINER`:** When nested under `Artist/Album (Year)`, parent directory name takes precedence for `artist` unless the parent is `Various Artists` or a known misfiled container (flagged for Pass 2 Auditor).

---

## 5. Atomic Album Cohesion (`backend/cohesion.py`)
- Enforce that any proposal targeting an `ALBUM_ROOT` or `BOX_SET_ROOT` writes **consistent** `album` and `album_artist` across 100% of audio tracks in that cluster.
- Reject partial-album proposals that would split one folder into multiple Jellyfin albums.
- Ignore macOS AppleDouble files (`._*`, `.DS_Store`, `Thumbs.db`) during scan and cohesion counting (surface them separately in Pass 2).

---

## 6. Pass 1 API Routes & Verification Checklist
- `GET /api/system/info` → returns `{ app_name: "Media Medic", short_name: "MM", version, roots, free_space_gb, integrations: { jellyfin, radarr, sonarr } }`
- `POST /api/music/scan` → walks `MUSIC_ROOT`, classifies every folder, populates `music_folders` + `music_tracks`.
- `GET /api/music/folders?role=...` → returns classified folder tree with parsed metadata and track counts.

### Verification Tests
- Unit tests for `folder_parser.py` covering `(GLR001) L.T.J. Bukem - ...`, `[GLR047] Nu Moon – Dark Matter - Sakhmet [VINYL-FLAC]`, `1977.12.06 - James Williams - Focus ...`, `2005-03-29 - Guero (DVD-A 5.1)`, `Speed, Glue & Shinki - Eve`, and `Bill Evans - Complete Riverside Recordings` (`BOX_SET_ROOT`).
- Verify `GET /api/system/info` reports live free space for both `D:` (`/media/music`) and `C:` (`/staging`) plus Radarr/Sonarr reachability.
