# Pass 3: Safe Atomic Writer, Rollback Ledger & Downstream Sync (`music-curator`)

**Target Agent:** Gemini Neon (Task Mode)  
**Project Root:** `D:\Jellyserve\music-curator\src`  
**Prerequisite:** Pass 2 verified and user has approved a test batch of proposals

---

## 1. Objective
Enable safe, reversible execution of approved proposals. Flip the music mounts to `:rw`, snapshot every file's original tags and path into a SQLite rollback ledger before modifying it, write uniform tags and folder hierarchies across both **Jellyfin** (`D:\Jellymedia\Music`) and **Control4** (`D:\Control4\Music-FLAC`), optimize embedded cover art for Control4's 1,000 MB Media Graphics limit, and trigger downstream library rescans.

---

## 2. Safety & Stack Requirements
* **Snapshot-Before-Write (Non-Negotiable):** Before modifying any file, serialize its complete original tag dictionary and absolute path into SQLite (`rollback_batches` and `rollback_items`).
* **Atomic File Moves & Cleanup:** Write tags first, then move files to the canonical layout `Album Artist/Album (Year)/Disc-Track - Title.ext` (sanitizing Windows-illegal characters `<>:"/\|?*`), and prune newly emptied source directories without deleting non-audio sidecars (`cover.jpg`, `folder.jpg`) until relocated.
* **Control4 & Jellyfin Parity:**
  * Resize oversized embedded cover art to a max of `800x800` JPEG (quality ~85) so Control4 stays well below its **1,000 MB Media Graphics limit**.
  * Support mirroring canonical tag fixes to `D:\Control4\Music-FLAC` (`/music/control4`) when matching tracks exist, without creating duplicates in Jellyfin.
* **Downstream Sync:**
  * Trigger a Jellyfin Music library refresh via Jellyfin REST API (`POST /Library/Refresh` using `JELLYFIN_URL` and `JELLYFIN_API_KEY` from `D:\Jellyserve\.env`).
  * Surface a clear Control4 Media Manager rescan reminder/checklist (`Update media database if file tags have changed`).
* **Design System Continuity (`loc.al` Parity):**
  * Extend Pass 1's CSS-first Tailwind v4 tokens (`frontend/src/index.css`), `@aredotna/tokens` 4-theme palettes (`light`, `dark`, `dawn`, `dusk`), `Areal` variable font (`--font-areal` + `tabular-nums`), `@aredotna/icons` + `lucide-react`, `class-variance-authority` variants, `cn()`, restrained frosted floating chrome + 1px Fresnel hairline rims (`specular-fx.ts`), and strictly stationary opacity-only `motion/react` transitions (`src/lib/motion.ts`, `FADE_EASE = [0.22, 1, 0.36, 1]`). Do not introduce unstyled browser alerts or off-theme components.

---

## 3. Multi-Subagent Workload Delegation

Dispatch the following **4 subagents** in parallel:

### Subagent A — Atomic Tag Writer & File Reorganizer
* **Owned Files:** `backend/writer.py`, `backend/artwork.py`
* **Tasks:**
  1. Implement `mutagen` tag writing across FLAC, MP3 (ID3v2.4), M4A/AAC, Ogg, WMA, and DSF (ID3v2) with strict error handling per file (never abort a batch silently; log per-file status).
  2. Implement `artwork.py` (using `Pillow`) to inspect embedded cover art and downscale images exceeding `800x800` or `500 KB` to Control4-safe JPEG.
  3. Implement safe path sanitization for Windows NTFS and atomic file relocation into `Album Artist/Album (Year)/Disc-Track - Title.ext`, preserving or moving album art sidecars.

### Subagent B — Rollback Ledger & Downstream Sync Engineer
* **Owned Files:** `backend/rollback.py`, `backend/sync.py`, updates to `backend/db.py` and `backend/main.py`
* **Tasks:**
  1. Add SQLite tables: `execution_batches`, `rollback_items` (original_path, new_path, original_tags_json, status, error_message, executed_at).
  2. Implement one-click **Batch Rollback** (`POST /api/batches/{id}/rollback`) that restores original embedded tags and moves files back to their exact original paths.
  3. Implement Jellyfin API refresh (`POST /api/sync/jellyfin`) and expose execution/rollback endpoints (`POST /api/batches/execute`, `GET /api/batches`, `GET /api/batches/{id}`).

### Subagent C — Frontend Execution, History & Rollback UI
* **Owned Files:** `frontend/src/pages/ExecuteBatch.tsx`, `frontend/src/pages/History.tsx`, `frontend/src/components/SyncStatusBar.tsx`
* **Tasks:**
  1. **Apply Approved Changes (`ExecuteBatch.tsx`):** Build a calm, high-clarity pre-flight sheet using `loc.al`'s 12-column settings/form primitives, 1px hairline borders, and generous whitespace:
     * Summary of queued file writes, moves, and artwork optimizations in `tabular-nums` typography.
     * Crisp monochrome toggle for **Control4 Cover Art Optimization** (`800x800` / `500 KB` cap).
     * Quiet monochrome live progress indicator and collapsible per-file execution log using stationary opacity-only `motion/react` updates (`src/lib/motion.ts`).
  2. **Execution History & Rollback (`History.tsx`):** Build an Are.na archival table with 1px hairline rows, `tabular-nums` timestamps/track counts, and **2-Layer in-place expansion** for per-file status/error logs. Pair the **Rollback Batch** button with a restrained frosted-scrim confirmation prompt (`glassModalVariants` + lightweight tint-only backdrop from `loc.al`)—never raw `window.confirm`.
  3. **Downstream Sync (`SyncStatusBar.tsx`):** Build a restrained frosted floating/sticky chrome bar with a 1px directional hairline rim, a one-click **Trigger Jellyfin Scan** button (with stationary opacity-only status feedback), and a clean inline **Control4 Rescan Checklist** indicator.
  4. Maintain WCAG AA contrast (≥ 4.5:1), full keyboard navigation, and `prefers-reduced-motion` / `prefers-reduced-transparency` compliance across all 4 themes (`light`, `dark`, `dawn`, `dusk`).

### Subagent D — Infrastructure & End-to-End Safety QA Agent
* **Owned Files:** `scripts/enable-rw-pass3.ps1`, `tests/test_writer_rollback.py`
* **Tasks:**
  1. Write a PowerShell 5.1 script (`scripts/enable-rw-pass3.ps1`) that backs up `D:\Jellyserve\docker-compose.yml`, switches `:ro` mounts to `:rw`, injects optional `JELLYFIN_URL` / `JELLYFIN_API_KEY` env vars from `.env`, validates Compose, and recreates `music-curator`.
  2. Write an end-to-end integration test on a temporary copy of real/synthetic audio files: **Scan → Propose → Approve → Execute → Verify Tags & Paths → Rollback → Verify Byte-Level/Tag-Level Restoration**.

---

## 4. Integration & Acceptance Criteria
1. End-to-end write + rollback test passes 100% on a temporary test library before `:rw` is enabled on production paths.
2. Executing an approved batch updates embedded tags and folder structure cleanly, optimizes oversized cover art, and records a complete rollback snapshot in SQLite.
3. Rolling back a batch restores original tags and file paths cleanly, and all Pass 3 views maintain `loc.al` Are.na visual parity across all 4 themes.
4. Triggering Jellyfin sync returns HTTP 204/200 and updates the Jellyfin music library.
