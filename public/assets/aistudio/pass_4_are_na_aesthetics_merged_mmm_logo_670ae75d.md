# Pass 4: Are.na Aesthetic Refinement & Merged MMM Logo (`music-curator` / Music Metadata Medic)

**Target Agent:** Gemini Neon (Task Mode)  
**Project Root:** `D:\Jellyserve\music-curator\src`  
**Prerequisite:** Passes 1–3 complete

---

## 1. Objective
Elevate **Music Metadata Medic** from a functional archival dashboard into a cohesive **Are.na-grade editorial instrument**. Replace the standalone triple-M mark with a tightly **merged MMM monogram** rendered as a crisp, single-color geometric SVG (`currentColor`) that inherits Are.na's utilitarian, Swiss-inspired aesthetic, and lock the entire layout to a single unified horizontal grid rail.

---

## 2. Merged MMM Logo Specification (Are.na Design Language)
* **Concept:** Three **M** letterforms fused into a single continuous architectural ligature—adjacent vertical stems share a single spine (`|\/|\/|\/|`), creating an unbroken rhythmic waveform/equalizer silhouette that reads simultaneously as `MMM`, an audio track waveform, and a surgical baseline.
* **Are.na Aesthetic Rules:**
  * Zero drop shadows, zero gradients, zero novelty medical-cross clutter competing inside the letterforms (if a subtle medic cue is desired, place a tiny isolated square `+` glyph as a separate terminal node aligned to the cap height, or keep it purely typographic).
  * **Monochrome & Crisp:** Uses `stroke="currentColor"` or flat `fill="currentColor"` on an exact integer `viewBox` (e.g., `0 0 64 24`) so it stays razor-sharp at 16px favicon size and 28px navbar size.
  * **Light / Dark Parity:** Flips automatically via CSS `currentColor`—no filter hacks needed for the SVG mark.
* **Deliverables:** `frontend/public/mmm-mark.svg`, `frontend/public/favicon.svg`, and a reusable `<MmmLogo />` React component.

---

## 3. Multi-Subagent Workload Delegation

Dispatch the following **3 subagents** in parallel:

### Subagent A — Brand & SVG Monogram Designer
* **Owned Files:** `frontend/public/mmm-mark.svg`, `frontend/public/favicon.svg`, `frontend/src/components/MmmLogo.tsx`
* **Tasks:**
  1. Construct the **merged MMM** geometric SVG monogram with shared vertical spines, uniform stroke weight (`2px`–`2.5px` optical equivalent), flat butt/square caps, and balanced negative space.
  2. Build `<MmmLogo variant="mark" | "lockup" />` where `lockup` pairs the merged MMM mark with `Music Metadata Medic` in crisp tight-tracked sans-serif (`-0.025em`).

### Subagent B — Layout Rail & Surface Architecture Engineer
* **Owned Files:** `frontend/src/index.css`, `frontend/src/components/Header.tsx`, `frontend/src/components/Layout.tsx`
* **Tasks:**
  1. Lock the sticky header, page headers, filter bars, and block grids to a **single mathematical layout rail** (`--content-max-width` + `--page-gutter`) so cards and headers align to the exact pixel at every viewport.
  2. Refine card/block surfaces with **1px hairline borders** (`--border-side`), subtle top-edge specular highlights (`--border-top-spec`), and neutral monochrome fills matching `loc.al` / Are.na channels.
  3. Enforce `font-variant-numeric: tabular-nums` on every track count, year, bitrate, similarity score, and batch timestamp.

### Subagent C — Block & Channel Density Auditor
* **Owned Files:** `frontend/src/components/ProposalCard.tsx`, `frontend/src/components/TagDiffTable.tsx`, `frontend/src/pages/AuditOverview.tsx`
* **Tasks:**
  1. Tighten vertical rhythm inside **Layer 1** cards so the decision summary, provenance chips, and `Approve` / `Edit` / `Skip` actions scan cleanly without wasted whitespace.
  2. Polish **Layer 2** expanded diff tables with hairline horizontal dividers, monospace file paths, and WCAG AA `−` / `+` change indicators.

---

## 4. Acceptance Criteria
1. The new **merged MMM** SVG renders crisply in the navbar and browser favicon across both light and dark modes.
2. Zero misaligned margins between the top bar, filter controls, and content grid from `390px` mobile up to `1440px+` desktop.
3. All numeric metadata uses `tabular-nums`.