# Pass 2: Normalization Engine & Human-in-the-Loop Triage Queue (`music-curator`)

**Target Agent:** Gemini Neon (Task Mode)  
**Project Root:** `D:\Jellyserve\music-curator\src`  
**Prerequisite:** Pass 1 deployed and verified (`:ro` mounts remain read-only during Pass 2)

---

## 1. Objective
Build the intelligence and review layer on top of Pass 1's SQLite index. The app must cluster near-duplicate artists, normalize `Album Artist` vs. track `Artist` attributions, optionally verify album tracklists against MusicBrainz/AcoustID, and present a fast, keyboard-driven **2-Layer Diff Triage Queue** where the user approves, edits, or skips proposed fixes before any file is ever touched.

---

## 2. Core Functional Requirements
* **Artist Normalization Rules:**
  * Separate featured/guest credits (`feat.`, `ft.`, `featuring`, `with`, `&`, `x`) out of `Album Artist` while preserving them in track-level `Artist` or `Title`.
  * Normalize casing, trailing whitespace, smart quotes, and leading `"The "` variants via `rapidfuzz` fuzzy clustering.
  * Persist approved mappings in a reusable `canonical_artists` alias table so future scans auto-resolve known variants.
* **Album Consolidation & Verification:**
  * Group scattered tracks belonging to the same release by normalized `(Album Artist, Album)` and folder proximity.
  * Enforce uniform `Album Artist`, `Album`, `Year`, `Disc Number`, and `Track Number` across every track in a proposed album cluster.
  * Optional **MusicBrainz API** lookup (rate-limited to ≤ 1 req/sec with a proper `User-Agent`) and optional **AcoustID (`fpcalc`)** fallback for untagged/ambiguous tracks.
* **Dry-Run Proposal Ledger:**
  * Every proposed change is stored in SQLite (`proposals` and `proposal_items` tables) with `status` (`pending`, `approved`, `skipped`, `edited`), `confidence_score`, and `provenance_chips` (e.g., `Album Artist normalization`, `Fuzzy match 96%`, `MusicBrainz Release ID`).
* **Design System Continuity (`loc.al` Parity):**
  * Extend Pass 1's CSS-first Tailwind v4 tokens (`frontend/src/index.css`), `@aredotna/tokens` 4-theme palettes (`light`, `dark`, `dawn`, `dusk`), `Areal` variable font (`--font-areal` + `tabular-nums`), `@aredotna/icons` + `lucide-react`, `class-variance-authority` variants, `cn()`, opt-in fine-pointer specular sheen (`specular-fx.ts`), and strictly stationary opacity-only `motion/react` transitions (`src/lib/motion.ts`, `FADE_EASE = [0.22, 1, 0.36, 1]`). Do not introduce competing UI frameworks or hardcoded colors.

---

## 3. Multi-Subagent Workload Delegation

Dispatch the following **4 subagents** in parallel:

### Subagent A — Normalization & Clustering Engine
* **Owned Files:** `backend/normalizer.py`, `backend/clusterer.py`
* **Tasks:**
  1. Implement deterministic string normalization and `feat.`/`ft.`/`&` splitting logic.
  2. Implement `rapidfuzz` artist clustering with configurable similarity threshold (default `90%`) and automatic generation of canonical artist proposals.
  3. Implement album consolidation grouping that detects scattered tracks across folders and flags multi-disc / compilation (`Various Artists`) edge cases.

### Subagent B — External Metadata & Proposal API
* **Owned Files:** `backend/musicbrainz.py`, `backend/proposals.py`, updates to `backend/db.py` and `backend/main.py`
* **Tasks:**
  1. Add SQLite tables: `canonical_artists`, `artist_aliases`, `proposals`, `proposal_items`.
  2. Implement a rate-limited MusicBrainz client (and optional `pyacoustid` helper) to enrich low-confidence album clusters with canonical release titles, years, and tracklists.
  3. Expose endpoints:
     * `POST /api/proposals/generate`
     * `GET /api/proposals?status=pending&kind=...`
     * `PATCH /api/proposals/{id}` (approve, skip, or edit target `Album Artist` / `Album` / `Year`)
     * `POST /api/proposals/batch-approve` (for high-confidence whitespace/casing/`feat.` fixes)
     * `GET/POST/DELETE /api/aliases` (manage canonical artist alias rules)

### Subagent C — Frontend 2-Layer Diff & Keyboard Triage UI
* **Owned Files:** `frontend/src/pages/TriageQueue.tsx`, `frontend/src/components/ProposalCard.tsx`, `frontend/src/components/TagDiffTable.tsx`, `frontend/src/pages/Aliases.tsx`
* **Tasks:**
  1. **Build the Triage Queue (`TriageQueue.tsx`, `ProposalCard.tsx`)** strictly using Pass 1's `loc.al` Are.na archival design system:
     * **Clean Surface Grammar:** Use 1px hairline borders, generous `p-6` card breathing room, monochrome archival surfaces across all 4 themes (`light`, `dark`, `dawn`, `dusk`), `cva` action/chip variants, and stationary opacity-only `motion/react` state transitions (`src/lib/motion.ts` — no slide/bounce/spring animations).
     * **Layer 1 (Default Card):** Single clear decision summary (*"Merge 11 fragmented folders into Miles Davis — Kind of Blue (1959)"*), quiet monochrome hairline provenance chips (`Fuzzy match 96%`, `feat. split` in `tabular-nums`), and immediately visible `Approve`, `Edit`, and `Skip` controls (inline editing in place—no 3rd-layer modals).
     * **Layer 2 (In-Place Expansion via `TagDiffTable.tsx`):** Per-track before/after tag diff table and proposed target path (`Album Artist/Album (Year)/Disc-Track - Title.ext`) in `tabular-nums` monospace styling.
  2. **Accessible, Theme-Safe Diffs:** Pair restrained semantic accents with explicit `−` / `+` prefixes, strikethroughs, and `Before` / `After` labels maintaining WCAG AA contrast (≥ 4.5:1) across all 4 `@aredotna/tokens` themes.
  3. **Keyboard Triage & Quiet Shortcut Rail:** Implement focus-managed shortcuts (`J`/`K` next/prev card with crisp 1px focus ring, `E` expand/collapse Layer 2 diff, `A` approve, `S` skip, `Shift+A` batch-approve visible high-confidence items) accompanied by a minimal, unobtrusive shortcut legend in the header or footer rail.
  4. **Canonical Artist Aliases (`Aliases.tsx`):** Build a clean archival ledger using `loc.al`'s 12-column settings/form primitives, 1px hairline rows, `tabular-nums` variant counts, and inline edit/delete controls. Respect `prefers-reduced-motion` and `prefers-reduced-transparency`.

### Subagent D — QA & Edge-Case Verification Agent
* **Owned Files:** `tests/test_normalizer.py`, `tests/test_proposals.py`
* **Tasks:**
  1. Test tricky attribution cases: `"Artist A feat. Artist B"`, `"The Beatles"` vs `"Beatles, The"`, `"AC/DC"` (slash in artist name), `"Various Artists"` compilations, and multi-disc albums.
  2. Verify MusicBrainz rate-limiting and graceful offline fallback when external metadata is disabled or unreachable.
  3. Confirm zero write operations occur on `/music/*` during Pass 2.

---

## 4. Integration & Acceptance Criteria
1. Generating proposals from the Pass 1 scan populates the Triage Queue with categorized, provenance-tagged clusters styled seamlessly with Pass 1's `loc.al` design tokens across all 4 themes.
2. User can step through proposals using `J`/`K`/`E`/`A`/`S`, edit a canonical artist or album title inline, and batch-approve obvious fixes.
3. All approved decisions persist in SQLite across container restarts, ready for Pass 3 execution.
