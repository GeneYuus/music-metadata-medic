# MM Pass 3: Music Safe Tag Writer, Atomic Rollback & Dual Sync (Jellyfin + Control4)

## Objective
Harden `backend/music_writer.py` (upgrading `backend/writer.py`) so every music tag write is strictly typed, Control4-compatible, immune to MusicBrainz ID reversion, backed by an atomic rollback journal, and wired to Jellyfin 12+ `FullRefresh` plus Control4 SMB dirty-state tracking.

---

## 1. Safe Multi-Format Tag Writer (`backend/music_writer.py`)

### 1.1 Strict Contract
`write_audio_tags(file_path: Path | str, tags: dict[str, Any], *, strip_mb_ids: bool = True) -> TagWriteResult`
- Always coerce `file_path = Path(file_path)` on entry (eliminates `AttributeError: 'str' object has no attribute 'suffix'`).
- Reject `._*` AppleDouble files immediately with `status="skipped_appledouble"`.
- **Format-Header Guard (M4A-as-MP3 / Misnamed Extension):** Inspect leading magic bytes (`fLaC`, `ID3`, `\xff\xfb`, `ftyp`, `OggS`, `RIFF`) before opening with `mutagen`. If a `.mp3` file actually has an `ftyp` MP4 header (or vice versa), handle safely without corrupting the file and log `FORMAT_MISMATCH`.

### 1.2 Control4 SMB + Jellyfin 12+ Tagging Rules
- **MP3 (`ID3`):** Always save as **ID3v2.3** (`v2_version=3`) for full Control4 SMB compatibility (`TPE1`, `TPE2`, `TALB`, `TRCK`, `TPOS`, `TYER`/`TDRC`).
- **FLAC / Ogg (`VorbisComment`):** Write uppercase canonical keys (`ARTIST`, `ALBUMARTIST`, `ALBUM`, `TRACKNUMBER`, `DISCNUMBER`, `DATE`).
- **M4A / MP4 (`MP4Tags`):** Write `©ART`, `aART`, `©alb`, `trkn`, `disk`, `©day`.
- **Mandatory Stale MusicBrainz ID Stripping (`strip_mb_ids=True`):** Whenever `album` or `album_artist` is modified, **strip** conflicting embedded MusicBrainz release/album-artist identifiers (`MUSICBRAINZ_ALBUMID`, `MUSICBRAINZ_RELEASEGROUPID`, `MUSICBRAINZ_ALBUMARTISTID`, `TXXX:MusicBrainz Album Id`, `TXXX:MusicBrainz Album Artist Id`, `----:com.apple.iTunes:MusicBrainz Album Id`). This prevents Jellyfin's MusicBrainz scraper from reverting local fixes back to wrong split-CD titles or wrong artists (like `Odyssey`).
- **Per-File Fault Isolation:** Batch applies wrap each file write in `try/except`, recording per-file status (`ok`, `skipped`, `error`) so one corrupt file never aborts a 300-track batch.

---

## 2. Atomic Rollback Journal (`backend/rollback.py`)

Before mutating any track or renaming/moving any music file:
1. Create a `music_rollback_batches` row (`batch_id`, `created_at`, `description`, `status='in_progress'`, `total_items`).
2. For each file, snapshot its **exact pre-write tag dictionary** (including any stripped MusicBrainz IDs) and **original file path** into `music_rollback_items`.
3. Execute writes inside chunked SQLite WAL `BEGIN IMMEDIATE` updates (`<= 400` IDs per query) so the local DB stays synchronized immediately without requiring a full re-walk.
4. Provide `POST /api/music/rollback/{batch_id}` to restore original tags and reverse any file renames/moves in reverse chronological order, marking the batch `rolled_back`.

---

## 3. Dual-Target Sync: Jellyfin 12+ & Control4 SMB (`backend/sync.py`)

### 3.1 Jellyfin 12+ API Integration
- Use `Authorization: MediaBrowser Token="{JELLYFIN_API_KEY}"`.
- Trigger targeted Music library refresh:
  `POST {JELLYFIN_URL}/Items/{JELLYFIN_MUSIC_LIB_ID}/Refresh?Recursive=true&MetadataRefreshMode=FullRefresh&ImageRefreshMode=Default&ReplaceAllMetadata=true&ReplaceAllImages=false`
- Poll `GET {JELLYFIN_URL}/ScheduledTasks` (`Scan Media Library`) to expose live `state` (`Running`/`Idle`) and `progress_pct` to the UI without blocking FastAPI workers.

### 3.2 Control4 SMB Dirty-State Tracker
- Control4 (`\\192.168.10.178\Music`) does not expose a headless scan API; it requires **Composer Pro → Media → Scan**.
- Every successful music tag write or folder change increments `sync_state.control4_dirty_count` and updates `control4_last_dirty_at`.
- Expose `POST /api/sync/control4/mark-scanned` so the user can clear the reminder badge once they run **Media → Scan** in Composer Pro.

---

## 4. Pass 3 API Routes & Verification Checklist
- `POST /api/music/apply` → executes approved proposals/audit fixes with live progress tracking (`job_id`), creates rollback batch, updates SQLite, marks Control4 dirty, and optionally triggers Jellyfin `FullRefresh`.
- `GET /api/music/rollback` → lists recent rollback batches with item counts and status.
- `POST /api/music/rollback/{batch_id}` → atomically reverts a batch.
- `GET /api/sync/status` → returns live Jellyfin scan state/progress + Control4 dirty count.
- `POST /api/sync/jellyfin/refresh?scope=music|movies|tv` → triggers targeted Jellyfin refresh.
- `POST /api/sync/control4/mark-scanned` → clears Control4 dirty state.

### Verification Tests
- Verify `write_audio_tags` accepts both `str` and `Path`, writes ID3v2.3 on MP3, strips `MUSICBRAINZ_ALBUMID`/`MUSICBRAINZ_ALBUMARTISTID`, and skips `._*` files.
- Verify applying a 3-track batch and calling `POST /api/music/rollback/{batch_id}` restores original tags byte-for-byte.
