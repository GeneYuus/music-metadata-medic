# MM Pass 6: Media Medic (MM) Fluent 2 Web Hub, Interactive Media Dropzone & End-to-End Controls

## Objective
Upgrade the frontend (`src/`) and add lightweight media intake routes (`backend/intake.py`) to turn **MM — Media Medic** into a complete, fully interactive **Microsoft Fluent 2 Web Design** hub (Windows 11 Mica/Acrylic aesthetic) for **Music**, **Movies & TV** (with live **Radarr + Sonarr** integration), **Drag-and-Drop Media Intake**, and **Background Jobs & Rollback** on desktop and mobile (`http://192.168.10.178:3090` / `http://100.78.162.22:3090`).

> **Build Invariant:** Keep `RUN npm install --no-audit --no-fund --legacy-peer-deps` in `Dockerfile` so `vite` / `esbuild` builds succeed cleanly inside Docker.

---

## 1. Fluent 2 Web Design System (`src/styles/fluent.css` & Theme Tokens)

Replace generic dark frames with a cohesive **Windows 11 Fluent 2** visual language:
- **Surfaces & Materials:**
  - **Mica Dark (default):** Base canvas `#202020` with subtle top-left radial ambient tint, Layer 1 cards `rgba(255, 255, 255, 0.05)` (`#2B2B2B` fallback), Layer 2 elevated flyouts/drawers `#2C2C2C` with Acrylic `backdrop-filter: blur(28px) saturate(140%)`, crisp `1px solid rgba(255, 255, 255, 0.08)` borders, and subtle top-edge specular highlight `inset 0 1px 0 rgba(255, 255, 255, 0.06)`.
  - **Optional Mica Light Mode** toggle in TopBar (`#F3F3F3` base, `#FFFFFF` Layer 1 cards, `rgba(0, 0, 0, 0.08)` borders).
- **Typography & Radii:**
  - Primary font: `'Segoe UI Variable', 'Segoe UI', system-ui, -apple-system, sans-serif`.
  - Numeric/technical font: `'Cascadia Mono', 'JetBrains Mono', monospace` with `font-variant-numeric: tabular-nums` for bitrates, GB, FPS, ETA, and track counts.
  - Fluent corner radii: `8px` cards, `6px` buttons/inputs, `12px` dialogs/flyouts, `999px` status badges and toggle switches.
- **Fluent Accent & Semantic Tokens:**
  - Accent: `#60CDFF` (Dark) / `#0067C0` (Light) for primary buttons, active nav indicator pill (`3px` left bar), and focus rings.
  - Status: Emerald `#6CCB5F` (Direct Play Ready / Clean / Connected), Amber `#FCE100` / `#F59E0B` (Remux Recommended / Review Required / Control4 Dirty), Cyan `#60CDFF` (**Foreign Film Protected** shield / Lossless `-c:v copy` / Arr Linked), Rose `#FF99A4` / `#EF4444` (Video Transcode Needed / High-Severity Anomaly / Disk Warning).
- **Fluent Controls (Strict Ergonomics):**
  - Replace all tiny HTML checkboxes with properly scaled **Fluent Toggle Switches** (`40px × 20px` pill track + smooth thumb) and segmented controls.
  - Keep dialogs, tooltips, and labels **concise and plain-spoken** (no verbose paragraphs). Collapse secondary configuration (Arr webhook URLs, HTPC lossless passthrough, external lookup toggles) inside **Fluent Expander** cards once configured.

---

## 2. App Shell & Navigation (`src/App.tsx`, `src/components/FluentNavShell.tsx`, `src/components/TopBar.tsx`)

### 2.1 Fluent NavigationView (Left Rail on Desktop, Bottom Tab Bar on Mobile `<= 768px`)
- **Logo / Wordmark:** Crisp geometric **`MM`** monogram + **`Media Medic`** (zero `MMM` or `Music Metadata Medic` remnants).
- **Primary Nav Items (with live badge counts):**
  1. **Intake & Hub** (Drag-and-Drop Media Dropzone, Quick Actions, System Health & Drive Headroom)
  2. **Movies & TV** (Roku Direct Play Inspector, Foreign-Film Shield, Interactive Stream Planner, Radarr/Sonarr Feed)
  3. **Music** (Folder Sovereignty Explorer, Anomaly Auditor, Disc Normalizer, Keyboard Triage Queue)
  4. **Jobs & Rollback** (Live `ffmpeg` Queue, Staging Backups on `C:`, Music Rollback History)
  5. **Settings & Integrations** (Collapsible Fluent Expanders for Radarr, Sonarr, Jellyfin, Control4 SMB, Staging Policy)

### 2.2 Acrylic TopBar & Live Status Strip
- **Global Search / Quick Path Bar** (filter movies/TV/albums or paste a server path under `/media/...`).
- **Live Integration Pills** (backed by `GET /api/system/info`):
  - **Jellyfin:** Connected/Scanning status + 1-click **Refresh** menu (`Music` / `Movies & TV`).
  - **Radarr & Sonarr:** Green connected dots + 1-click **Sync Arr** button.
  - **Control4 SMB:** Shows `Synced` or `N pending` with 1-click **Mark Scanned**.
  - **Drive Headroom:** Compact tabular pills for `D:\Jellymedia` free GB and `C:\Temp (/staging)` free GB.

---

## 3. Interactive Media Dropzone & Instant Intake (`backend/intake.py` + `src/components/MediaDropzone.tsx`)

Make the app immediately interactive—not a passive status frame—by supporting **both** browser drag-and-drop uploads and 1-click library scans:

### 3.1 Backend Intake Endpoints (`backend/intake.py`, registered in `backend/main.py`)
- `POST /api/intake/upload` (multipart streaming upload directly to `/staging/intake/<intake_id>/<filename>`, writing in `1 MB` chunks so large media files never buffer in RAM):
  - **Video extensions** (`.mkv`, `.mp4`, `.mov`, `.avi`, `.ts`, `.m4v`): Runs Pass 4 `ffprobe` + Roku Compatibility Inspector + Foreign-Film Detector immediately, registers the item in `video_files` (tagged `source="intake"`), and returns the full inspection + `VideoPlan` JSON.
  - **Audio extensions** (`.flac`, `.mp3`, `.m4a`, `.dsf`, `.wav`, `.ogg`, `.opus`): Reads embedded tags + magic-byte format verification immediately and returns editable metadata + anomaly checks.
- `POST /api/intake/path`: Accepts a server path under `/media/music`, `/media/movies`, `/media/tv`, or `/staging`, inspects it immediately, and returns the live plan/tags without waiting for a full library scan.
- `GET /api/intake/{intake_id}/download`: Streams the converted/fixed output file back to the user's browser for local download.
- `POST /api/intake/{intake_id}/commit`: Moves a verified intake output from `/staging/intake/` into the chosen library root (`/media/movies`, `/media/tv`, or `/media/music`) and triggers Jellyfin + Radarr/Sonarr rescan.

### 3.2 Frontend Dropzone & Instant Action Flow (`src/components/MediaDropzone.tsx`)
- **Global Drag-and-Drop Overlay** (dragging any file anywhere over the browser window highlights an Acrylic Fluent drop target) **plus** an always-accessible **Drop Media Card** on the Intake & Hub page and Movies & TV / Music headers.
- Supports multi-file drag-and-drop and click-to-browse (`<input type="file" multiple>`), showing a crisp Fluent linear progress bar (`MB/s`, `%`) during upload.
- **Instant Interactive Flyout on Drop:**
  - **Video dropped:** Automatically opens the **Interactive Stream Planner Drawer** (`VideoPlanDrawer.tsx`) so the user can inspect streams, confirm/override origin language, toggle `Default Audio (Original vs. English Dub)`, toggle `Keep Lossless for HTPC`, and click **Convert / Remux Now** (with 1-click **Download** or **Move to Library** when done).
  - **Audio dropped:** Opens a **Quick Tag & Fix Flyout** with inline editable `Album Artist`, `Artist`, `Album`, `Year`, `Disc`, `Track`, ID3v2.3 & MusicBrainz-strip Fluent toggles, and **Apply Fix** / **Download** / **Move to Music Library**.
- **1-Click Library Action Bar** directly below the dropzone: **Scan Movies & TV**, **Scan Music Library**, **Sync Radarr/Sonarr**, and **Run Music Anomaly Audit**.

---

## 4. Movies & TV Workspace (`src/pages/VideoHubOverview.tsx` & `src/components/VideoPlanDrawer.tsx`)

Wire every button and control to live Pass 4 & Pass 5 endpoints:
- **Fluent CommandBar:** **Scan Movies & TV** (`POST /api/video/scan`), **Sync Arr** (`POST /api/arr/sync`), **Queue Selected** (`POST /api/video/jobs`), and segmented filter pills (`All`, `Needs Remux`, `Foreign Protected`, `Review Required`, `Video Transcode`, `Direct Play Ready`).
- **Inspector Table:** Shows `Title · Size · Resolution/HDR`, `Roku Status` badge, `Origin / Foreign Protected` shield with source (`Radarr` / `Sonarr` / `Jellyfin` / `Forensic`), `Before -> After` audio summary, and inline **Plan / Remux** button.
- **Interactive Stream Planner Flyout (`VideoPlanDrawer.tsx`):**
  - Side-by-side **Current Streams** vs. **Planned Roku Output** (Video Copy vs. opt-in Transcode, Audio 5.1 AC3 + 2.0 AAC + Foreign-Origin protection lock, English SRTs, dropped PGS/MJPEG).
  - Live interactive controls: Origin Language dropdown (unlocks `Review Required` items via `POST /api/video/files/{id}/confirm-origin`), Fluent toggle switches for `Default Track (Original vs. English Dub)`, `Preserve Lossless for HTPC`, and `Allow Video Transcode` (opt-in only).
  - Preflight bar showing estimated size, `/staging` route (`ALWAYS_USE_STAGING=true`), free space check, and primary **Queue Remux** button.
- **Collapsible Radarr/Sonarr Expander:** Copy-ready webhook URLs (`http://music-curator:3090/api/webhooks/radarr`, `http://music-curator:3090/api/webhooks/sonarr`), connection test buttons, **Auto-Remux Audio on Import** Fluent toggle, and live recent-imports list.

---

## 5. Music Workspace (`src/pages/MusicAnomalyAuditor.tsx`, `FoldersExplorer.tsx`, `DiscNormalizerView.tsx`, `TriageQueue.tsx`)

Unify all existing Music views inside the Fluent NavigationView with consistent Acrylic cards, Fluent toggle switches, and zero dead buttons:
- **Folder Sovereignty Explorer:** Tree/table view of `ALBUM_ROOT`, `BOX_SET_ROOT`, and `DUMP_OR_SINGLES_CONTAINER` with 1-click **Scan Music** and **Inspect Folder**.
- **Anomaly Auditor Workbench:** Detector filter pills (`1-Artist AA Mismatch`, `Split-Single`, `Catalog/Date Leak`, `Shattered Box Set`, `Multi-Artist Split`, `AppleDouble ._*`), **Select All High-Confidence**, **Apply Selected** (with live progress + automatic rollback batch), and **Dismiss**.
- **Keyboard Triage Queue:** Folder-cluster diff cards (`A` Approve, `S` Skip, `D` Dismiss, `J`/`K` Next/Prev).

---

## 6. Jobs & Rollback Workspace (`src/pages/JobsAndRollback.tsx`)

- **Live FFmpeg Queue:** 1-second non-blocking polling of `GET /api/video/jobs` showing active stage (`Remuxing -> Verifying -> Swapping -> Notifying`), Fluent progress bar, `fps`, `speed`, `ETA`, staging path, and **Cancel** (`POST /api/video/jobs/{id}/cancel`).
- **Staging Backups (`/staging/backups`):** Lists `.orig` backups with total GB reclaimable on `C:`, **Rollback to Original** (`POST /api/video/jobs/{id}/rollback`), and **Delete Backup** (`DELETE /api/video/jobs/{id}/backup`).
- **Music Rollback History:** Lists applied batches with timestamp, track count, and **1-Click Rollback**.

---

## 7. Pass 6 Verification Checklist
- Verify `Dockerfile` keeps `--legacy-peer-deps` and `npm run build` succeeds with zero TypeScript/Vite errors.
- Verify dragging & dropping a sample `.mkv` or `.flac` file uploads cleanly to `/staging/intake/`, opens the interactive planner flyout, and queues/executes a real job.
- Verify all Fluent controls use properly scaled toggle switches (no tiny checkboxes), Mica/Acrylic dark surface contrast meets WCAG `>= 4.5:1`, and layout stays overflow-free down to `390px` mobile width.
- Verify zero references to `MMM` or `Music Metadata Medic` remain in visible UI copy, page `<title>`, or favicon/manifest.
