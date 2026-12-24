# Pass 5: Motion, Accessibility & Final Polish (`music-curator`)

**Target Agent:** Gemini Neon (Task Mode)  
**Project Root:** `D:\Jellyserve\music-curator\src`  
**Prerequisite:** Pass 4 complete

---

## 1. Objective
Finalize the tactile feel, accessibility, and resilience of **Music Metadata Medic** without adding visual noise. Add fast, disciplined transitions aligned with your archival aesthetic, verify full keyboard triage ergonomics, and confirm zero regressions before daily use.

---

## 2. Multi-Subagent Workload Delegation

Dispatch the following **3 subagents** in parallel:

### Subagent A — Micro-Interaction & Motion Engineer
* **Owned Files:** `frontend/src/styles/motion.css`, minor updates to `frontend/src/components/ProposalCard.tsx`
* **Tasks:**
  1. Add a snappy fast-fade entrance (`~145ms`, `cubic-bezier(0.2, 0.8, 0.2, 1)`) for initial channel/block lists with subtle staggered delays capped at the first 8 visible items.
  2. Smooth **Layer 1 → Layer 2** expansion and active-state pill transitions without layout shift or jank.
  3. Wrap all animations in `@media (prefers-reduced-motion: no-preference)`.

### Subagent B — Accessibility & Keyboard Ergonomics Auditor
* **Owned Files:** `frontend/src/hooks/useTriageShortcuts.ts`, focus-ring updates in `frontend/src/index.css`
* **Tasks:**
  1. Verify every interactive control (`Approve`, `Edit`, `Skip`, `Rollback Batch`, `Trigger Jellyfin Scan`) has a visible `:focus-visible` ring and an accurate `aria-label`.
  2. Confirm `J`/`K`/`E`/`A`/`S` shortcuts are disabled when focus is inside an `<input>`, `<textarea>`, or `<select>` so inline editing never triggers accidental approvals.
  3. Audit contrast ratios across light and dark modes (≥ 4.5:1 for body text and diff badges).

### Subagent C — Final QA & Build Verification Agent
* **Owned Files:** `scripts/verify-ui.ps1` (optional)
* **Tasks:**
  1. Run a clean production frontend build (`npm run build`) and Docker image rebuild (`docker compose -f D:\Jellyserve\docker-compose.yml up -d --build --no-deps --force-recreate music-curator`).
  2. Confirm `Status=running`, `Restarts=0`, `Health=healthy`, and `/api/health` responds `200 OK`.

---

## 3. Acceptance Criteria
1. Keyboard triage (`J`/`K`/`E`/`A`/`S`) feels instant, with no accidental triggers while editing text inputs.
2. Reduced-motion preference disables non-essential transitions cleanly.
3. Production container builds cleanly and stays healthy with zero console errors.