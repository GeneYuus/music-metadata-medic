# Pass 1: Read-Only Audit Container & Are.na-Style UI (`music-curator`)

**Target Agent:** Gemini Neon (Task Mode)  
**Project Root:** `D:\Jellyserve\music-curator\src`  
**Execution Mode:** Multi-subagent parallel execution (strictly read-only music mounts `:ro`)

---

## 1. Objective
Scaffold and deploy the `music-curator` Docker container in `D:\Jellyserve\docker-compose.yml`. In Pass 1, the application must **never modify audio files**. It scans the mounted music libraries, indexes embedded tags and folder paths into SQLite, detects fragmented albums and artist attribution duplicates, and renders an Are.na-inspired archival audit dashboard on port `3090`.

---

## 2. Environment & Stack Constraints
* **Host OS:** Windows (`media-server`, LAN `192.168.10.178`, Tailscale `100.78.162.22`). All host scripts must be **PowerShell 5.1 compatible** (no `&&`, write files as UTF-8 without BOM).
* **Compose File:** `D:\Jellyserve\docker-compose.yml` — always use **forward slashes** for Windows bind mounts (e.g., `D:/Jellymedia/Music:/music/jellyfin:ro`) to prevent Tugtainer parsing errors.
* **Port:** `3090:3090` (unused across the existing Jellyserve stack).
* **Container Protection:** Include label `dev.quenary.tugtainer.protected: "true"`.
* **Healthcheck:** Use `curl -fsS http://127.0.0.1:3090/api/health` (install `curl` in the container; do not use `wget`).
* **Database:** SQLite stored in a named Linux volume (`music_curator_data:/data`) to avoid Windows NTFS file-locking issues.
* **Music Mounts (Pass 1 = Read-Only):**
  * `D:/Jellymedia/Music:/music/jellyfin:ro`
  * `D:/Control4/Music-FLAC:/music/control4:ro` (optional/gracefully skipped if path is absent)
* **Design Reference (`GeneYuus/loc.al` / `D:\Jellyserve\loc.al\src`):**
  * Mirror the exact `loc.al` style stack: **Tailwind CSS v4** (`tailwindcss@4.1.11`, `@tailwindcss/postcss@4.1.11`, `@tailwindcss/typography`), **`@aredotna/tokens`** (`^1.0.2`), **`@aredotna/icons`** (`^0.2.0`), **`lucide-react`** (`^0.553.0`), **`clsx`**, **`tailwind-merge`**, **`class-variance-authority`**, and **`motion`** (`^15.0.2`). *(Skip `three`—no 3D/WebGL needed in Pass 1.)*
  * Use the `Areal` variable font bundled at `@aredotna/tokens/fonts/areal.woff2`, monochrome archival surfaces, 1px hairline borders, tabular monospace metadata, stationary opacity-only fades, and generous whitespace.

---

## 3. Multi-Subagent Workload Delegation

Dispatch the following **4 subagents** in parallel. Do not allow overlapping file ownership.

### Subagent A — Infrastructure & Docker Architect
* **Owned Files:** `Dockerfile`, `.dockerignore`, `docker-compose.snippet.yml`, `scripts/deploy-pass1.ps1`
* **Tasks:**
  1. Create a multi-stage `Dockerfile` (Node 22 builder for the React/Vite frontend; Python 3.12 `bookworm-slim` runtime with `curl` installed, serving both FastAPI and the built static frontend on port `3090`).
  2. Define the `music-curator` service snippet with `3090:3090`, `music_curator_data:/data`, `:ro` music mounts, `TZ=America/New_York`, `dev.quenary.tugtainer.protected: "true"`, and `curl` healthcheck.
  3. Write an idempotent PowerShell 5.1 deployment script (`scripts/deploy-pass1.ps1`) that backs up `D:\Jellyserve\docker-compose.yml`, injects `music-curator` under `services:`, validates with `docker compose config --quiet`, builds, and starts only `music-curator`.

### Subagent B — Backend & Tag Scanner Engineer
* **Owned Files:** `backend/main.py`, `backend/scanner.py`, `backend/db.py`, `backend/models.py`, `backend/requirements.txt`
* **Tasks:**
  1. Set up FastAPI + SQLite (`wal` mode) with tables: `scan_runs`, `tracks` (path, library_root, format, artist, album_artist, album, title, track_no, disc_no, year, bitrate, mtime, file_size), and `audit_issues`.
  2. Implement a recursive, read-only `mutagen` scanner supporting `.flac`, `.mp3`, `.m4a`, `.aac`, `.ogg`, `.wma`, and `.dsf` (ID3v2).
  3. Implement audit detectors that flag:
     * **Split Albums:** Albums with 1–2 tracks, or folders where tracks share an `album` name but have differing `album_artist` values.
     * **Missing `Album Artist`:** Tracks where `album_artist` is blank or falls back to noisy track-level `artist`.
     * **Artist Micro-Duplicates:** Preliminary grouping of artists differing only by casing, whitespace, punctuation, or `feat.`/`ft.`/`&` tokens.
  4. Expose endpoints: `GET /api/health`, `POST /api/scan` (background task), `GET /api/scan/status`, `GET /api/audit/summary`, `GET /api/audit/artists`, and `GET /api/audit/albums`.

### Subagent C — Frontend & Are.na Design System Engineer
* **Owned Files:** `frontend/**` (React + Vite + TypeScript + Tailwind v4)
* **Tasks:**
  1. **Install `loc.al` Style Stack (`frontend/package.json`):**
     * Dependencies: `@aredotna/tokens` (`^1.0.2`), `@aredotna/icons` (`^0.2.0`), `lucide-react` (`^0.553.0`), `clsx` (`^2.1.1`), `tailwind-merge` (`^3.3.1`), `class-variance-authority` (`^0.7.1`), `motion` (`^15.0.2`), `postcss` (`^8.5.6`), `autoprefixer` (`^10.4.21`).
     * DevDependencies: `tailwindcss` (`4.1.11`), `@tailwindcss/postcss` (`4.1.11`), `@tailwindcss/typography` (`^0.5.19`).
  2. **Port `loc.al` Design System (`D:\Jellyserve\loc.al\src`) to React + Vite:**
     * **CSS-First Tailwind v4 (`postcss.config.mjs` + `frontend/src/index.css`):** Port `src/app/globals.css` using `@import "tailwindcss";`, `@custom-variant dark (&:where(.dark, .dark *));`, and `@theme inline` (no `tailwind.config.*`). Preserve the 4 theme palettes (`light`, `dark`, `dawn`, `dusk`) mapped from `@aredotna/tokens`, 1px hairline borders, density tokens, and restrained specular/frosted surface utilities.
     * **Variable Font (`Areal`):** Load `@aredotna/tokens/fonts/areal.woff2` via CSS `@font-face` in `index.css` (replacing `next/font/local` from `loc.al`'s `layout.tsx`), mapped to `--font-areal` (`font-weight: 100 900`, `font-display: swap`) with tabular monospace numerals for track/bitrate metadata.
     * **Theme, Motion & Utility Modules:** Port `src/lib/tokens.ts`, `src/hooks/use-theme.ts` (plus a FOUC-free theme/density init `<script>` in `frontend/index.html`), `src/lib/motion.ts` (stationary opacity-only `motion/react` fade variants with `FADE_EASE = [0.22, 1, 0.36, 1]` and no spatial displacement or springs), `src/lib/specular-fx.ts` (opt-in fine-pointer specular sheen), and `src/lib/utils.ts` (`cn()`).
  3. **Build the Audit Overview** using the Are.na **Channels & Blocks** visual grammar:
     * Top bar: Scan trigger button, live progress indicator, theme switcher, and library counters (Total Tracks, Split Albums, Duplicate Artist Variants).
     * Main grid: **Artists as Channels**, **Fragmented Albums as Blocks**, with clean filtering (`All`, `Split Albums`, `Duplicate Artists`, `Missing Album Artist`).
     * **2-Layer Progressive Disclosure:** Clicking a block expands **Layer 2** in place to show the raw file paths, embedded `Artist` vs. `Album Artist` tags, and format/bitrate metadata—no 3rd-layer modals.
  4. Ensure WCAG AA contrast (≥ 4.5:1), `prefers-reduced-motion` / `prefers-reduced-transparency` respect, and full keyboard navigation.

### Subagent D — QA & Verification Agent
* **Owned Files:** `tests/test_scanner.py`, `tests/test_api.py`
* **Tasks:**
  1. Write unit tests using synthetic temp audio files (or mocked `mutagen` tags) verifying split-album detection, missing `Album Artist` flags, and `.dsf`/`.flac`/`.mp3` parsing.
  2. Verify `/api/health` returns `{"status": "ok", ...}` and confirm the container mounts are strictly `:ro`.

---

## 4. Integration & Acceptance Criteria
1. All subagent deliverables integrate cleanly into `D:\Jellyserve\music-curator\src`.
2. `docker compose -f D:\Jellyserve\docker-compose.yml config --quiet` passes with exit code `0`.
3. `music-curator` runs with `Status=running`, `Restarts=0`, and `Health=healthy`.
4. Opening `http://localhost:3090` loads the Are.na-styled Audit UI, triggers a read-only scan of `/music/jellyfin`, and displays real split-album and duplicate-artist counts without modifying any files on disk.
