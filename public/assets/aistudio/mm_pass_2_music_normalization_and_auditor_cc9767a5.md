# MM Pass 2: Music Disc & Box-Set Normalization and Library Anomaly Auditor

## Objective
Implement deterministic **Disc & Box-Set Normalization** plus a fast, pure-SQLite **Music Library Anomaly Auditor** (`backend/music_auditor.py`) that detects every structural and attribution defect across the music library — including the exact `album_artist != artist` bleeds, split-single misattributions, shattered box sets, and AppleDouble junk files found in live library operations.

---

## 1. Disc & Box-Set Normalizer (`backend/disc_normalizer.py`)

### 1.1 Canonical `Disc N` Naming
- Recognize legacy disc subfolder names: `CD 1`, `CD01`, `Disk 2`, `Disc 03`, `CD 3 (Bonus)`, `Plate A`, `Side A`.
- Propose canonical rename to `Disc N` (e.g., `CD 3` → `Disc 3`) and normalize every track's `disc_no` / `disc_total` tag inside that folder.
- **Zero-Overwrite Safety:** Before renaming or moving any file into `Disc N`, verify destination path does not already exist; if a collision occurs, abort that item and emit a `COLLISION` warning.

### 1.2 Flat Multi-Disc Dual-Mode Resolver
For `ALBUM_ROOT` folders with `>= 2` discs stored flat in one directory (filenames matching `^(\d+)-(\d+)` or distinct `disc_no` tags):
- **Mode A — `TAG_ONLY` (Default):** Leave files in place (`relocate_files: false`), ensure `disc_no`, `disc_total`, `track_no`, `album`, and `album_artist` are uniform across all tracks.
- **Mode B — `MATERIALIZE_DISCS` (Explicit Opt-In):** Create `Disc 1..N` subfolders and move matching tracks cleanly, then remove empty legacy folders.

### 1.3 Duplicate `(disc_no, track_no)` & Year Unification
- Detect duplicate `(disc_no, track_no)` pairs within an `ALBUM_ROOT` (common cause of concatenated or split albums in Jellyfin/Control4).
- Infer missing `disc_no` from filename prefix (`^(\d+)-(\d+)`) or parent `Disc N`.
- Unify divergent `year` tags within the same `ALBUM_ROOT` or `BOX_SET_ROOT` (preferring folder year if parsed, else modal non-null track year) so Jellyfin does not fragment one album across multiple years.

---

## 2. Music Anomaly Auditor (`backend/music_auditor.py`)

Runs purely against SQLite (`music_tracks`, `music_folders`) in `< 1 second` (zero slow NTFS full-library walks), with targeted header probes only for suspect files. Produces typed `MusicAuditFinding` records stored in `music_audit_findings`.

### 2.1 Required Anomaly Detectors

| Detector Code | Severity | Detection Rule | Auto-Fix Proposal |
| :--- | :--- | :--- | :--- |
| `SINGLE_ARTIST_AA_MISMATCH` | `HIGH` | All tracks in a folder share 1 distinct `artist` (case-insensitive), yet `album_artist` is empty, `Various Artists`, or a **different artist** (ignoring punctuation/case-only diffs like `Q Project` vs `Q.-Project`). Catches label-mate bleed (e.g. `Odyssey` on Blame's `360° Clic`, `Source Direct` on Blame, `PFM` on Big Bud, `2 Bob Soundsystem` on Makoto/Nookie/Intense). | Set `album_artist = artist` (title-casing ALL-CAPS names like `MAKOTO`), strip stale `MUSICBRAINZ_ALBUMID` / `MUSICBRAINZ_ALBUMARTISTID`. |
| `SPLIT_SINGLE_MISATTRIBUTION` | `HIGH` | Single-artist folder (`1` distinct `artist`) whose `album` title contains `>= 3` slash-separated tracks (typical split CD maxi-single like `360° Clic / Overhead Projections / Night Train / Chord Data`) OR whose `album_artist` does not match the sole `artist`. | Propose attributing solely to the owned `artist` and trimming the album title to the solo 12" release when catalog ID matches. |
| `CATALOG_OR_DATE_IN_AA` | `HIGH` | `album_artist` matches `^\([A-Z]+\d+\)`, `^\[[A-Z]+\d+\]`, `^\d{4}[.\-]\d{2}`, or contains `–` / folder-name suffix (`Nu Moon – Dark Matter`, `Santana - Abraxas - DVD-A`). | Replace `album_artist` (and clean `album`) from `folder_parser.py` + track `artist`. |
| `MULTI_ARTIST_NON_VA_SPLIT` | `MEDIUM` | Folder has `>= 2` distinct track `artist` values (true split or compilation), yet `album_artist` is neither `Various Artists` nor a joint collaboration covering the artists. | Propose `album_artist = "Various Artists"` while preserving per-track `artist` (safest for both Jellyfin + Control4). |
| `SHATTERED_BOX_SET` | `HIGH` | Tracks with sequential disc prefixes (`1-01`, `2-01`...) or shared box-set name scattered across sibling artist folders (e.g. `Bill Evans` + `Bill Evans Trio`, or `Carney` + `Datapanik`). | Propose unified `BOX_SET_ROOT` consolidation (opt-in move) + unified `album`/`album_artist`/`disc_no`. |
| `CROSS_FOLDER_ALBUM_SPLIT` | `MEDIUM` | Same `(album_artist, album)` appears in two different folders (e.g. `Various Artists/Connectivity! (disc 1)` + `Mahogany/Connectivity!`). | Propose folder merge or album disambiguation. |
| `APPLEDOUBLE_OR_CORRUPT` | `LOW` | Filename starts with `._` (macOS resource fork) or fails `mutagen.File()` header open (`can't sync to MPEG frame`, `M4A-as-MP3`). | Flag `._*` for safe 1-click cleanup (never auto-deleted without confirmation); flag corrupt real audio for manual inspection. |
| `FOLDER_VS_TAG_DRIFT` | `MEDIUM` | Parsed folder `album` differs materially from embedded `album` tag (e.g. `Ask Me No Questions` tagged as `John Peel's Dandelion Singles Collection`). | Propose aligning embedded `album` + `year` to folder sovereignty. |

### 2.2 Attribution Policy Matrix (Baked into Proposals)
1. **Solo release or partial split (only 1 artist's tracks present):** `album_artist` = that sole `artist`. Never assign another artist from a split CD or compilation.
2. **True split release / compilation (`>= 2` artists present in folder):** `album_artist = "Various Artists"` (prevents bogus literal `"Artist A / Artist B"` artist entries in Control4 and Jellyfin), with accurate per-track `artist`.
3. **True joint collaboration (both artists credited on every track, e.g., `Bukem & The Peshay`):** Preserve joint `album_artist`.

---

## 3. Pass 2 API Routes & Verification Checklist
- `POST /api/music/audit/run` → executes all detectors in SQLite, stores `music_audit_findings`, returns summary counts by detector code and severity.
- `GET /api/music/audit/findings?code=...&severity=...&status=open` → returns paginated findings with proposed tag/folder diffs.
- `POST /api/music/audit/findings/{id}/dismiss` → marks legitimate exceptions (e.g. real single-track VA compilations like `URGH! A Music War`) as `dismissed` so they do not resurface.

### Verification Tests
- Feed a fixture DB mirroring the live anomalies (`Ils/360° Clic...` with `AA=Odyssey`, `GLR019` with `AA=DJ DB`, `[GLRMA004]` with `AA=Source Direct`, `(GLR035)` with `AA=(GLR035)`, `._33bpm.mp3`, and legit VA comp `URGH! A Music War`).
- Verify high-severity findings trigger for all misattributions, `._33bpm.mp3` is classified as `APPLEDOUBLE_OR_CORRUPT`, and `Q Project` vs `Q.-Project` is ignored by alphanumeric normalization.
