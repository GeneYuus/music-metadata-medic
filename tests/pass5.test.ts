import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {resolve} from 'node:path';
import test from 'node:test';
import {
  isEditableEventTarget,
  resolveTriageShortcutAction,
  type TriageShortcutState,
} from '../src/hooks/useTriageShortcuts.ts';

function parseHexColor(hex: string): [number, number, number] {
  const clean = hex.trim().replace(/^#/, '');
  assert.equal(clean.length, 6, `Expected 6-digit hex color, got ${hex}`);
  return [
    parseInt(clean.slice(0, 2), 16),
    parseInt(clean.slice(2, 4), 16),
    parseInt(clean.slice(4, 6), 16),
  ];
}

function relativeLuminance(hex: string): number {
  const [r, g, b] = parseHexColor(hex).map((v) => {
    const s = v / 255;
    return s <= 0.03928 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4;
  });
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

function contrastRatio(fgHex: string, bgHex: string): number {
  const l1 = relativeLuminance(fgHex);
  const l2 = relativeLuminance(bgHex);
  const lighter = Math.max(l1, l2);
  const darker = Math.min(l1, l2);
  return (lighter + 0.05) / (darker + 0.05);
}

function extractThemeVars(css: string, selectorRegex: RegExp): Record<string, string> {
  const match = css.match(selectorRegex);
  assert.ok(match, `Could not find theme block matching ${selectorRegex}`);
  const block = match[1];
  const vars: Record<string, string> = {};
  const varPattern = /(--mc-[a-z-]+)\s*:\s*(#[0-9a-fA-F]{6})\s*;/g;
  let m: RegExpExecArray | null;
  while ((m = varPattern.exec(block)) !== null) {
    vars[m[1]] = m[2];
  }
  return vars;
}

const DEFAULT_STATE: TriageShortcutState = {
  itemCount: 5,
  editingActive: false,
  canMutateActive: true,
  canBatchApprove: true,
};

test('useTriageShortcuts: J/K/E/A/S and Shift+A dispatch when focus is outside inputs', () => {
  const cardTarget = {tagName: 'ARTICLE', isContentEditable: false} as unknown as EventTarget;

  assert.equal(
    resolveTriageShortcutAction({key: 'j', target: cardTarget}, DEFAULT_STATE),
    'next',
  );
  assert.equal(
    resolveTriageShortcutAction({key: 'k', target: cardTarget}, DEFAULT_STATE),
    'prev',
  );
  assert.equal(
    resolveTriageShortcutAction({key: 'e', target: cardTarget}, DEFAULT_STATE),
    'expand',
  );
  assert.equal(
    resolveTriageShortcutAction({key: 'a', target: cardTarget}, DEFAULT_STATE),
    'approve',
  );
  assert.equal(
    resolveTriageShortcutAction({key: 's', target: cardTarget}, DEFAULT_STATE),
    'skip',
  );
  assert.equal(
    resolveTriageShortcutAction(
      {key: 'A', shiftKey: true, target: cardTarget},
      DEFAULT_STATE,
    ),
    'batch_approve',
  );
});

test('useTriageShortcuts: disables J/K/E/A/S inside INPUT, TEXTAREA, SELECT, and contentEditable', () => {
  const editableTargets: EventTarget[] = [
    {tagName: 'INPUT', isContentEditable: false} as unknown as EventTarget,
    {tagName: 'TEXTAREA', isContentEditable: false} as unknown as EventTarget,
    {tagName: 'SELECT', isContentEditable: false} as unknown as EventTarget,
    {tagName: 'DIV', isContentEditable: true} as unknown as EventTarget,
    {
      tagName: 'SPAN',
      isContentEditable: false,
      closest: () => ({tagName: 'INPUT'}),
    } as unknown as EventTarget,
  ];

  for (const target of editableTargets) {
    assert.equal(isEditableEventTarget(target), true);
    for (const key of ['j', 'k', 'e', 'a', 's']) {
      assert.equal(
        resolveTriageShortcutAction({key, target}, DEFAULT_STATE),
        null,
        `Key "${key}" should be blocked inside editable control`,
      );
    }
    assert.equal(
      resolveTriageShortcutAction({key: 'A', shiftKey: true, target}, DEFAULT_STATE),
      null,
    );
  }
});

test('useTriageShortcuts: Escape exits inline edit mode while blocking other shortcuts during editing', () => {
  const inputTarget = {tagName: 'INPUT', isContentEditable: false} as unknown as EventTarget;
  const editingState: TriageShortcutState = {
    ...DEFAULT_STATE,
    editingActive: true,
  };

  assert.equal(
    resolveTriageShortcutAction({key: 'Escape', target: inputTarget}, editingState),
    'close_edit',
  );
  assert.equal(
    resolveTriageShortcutAction({key: 'a', target: null}, editingState),
    null,
  );
  assert.equal(
    resolveTriageShortcutAction(
      {key: 'a', ctrlKey: true, target: null},
      DEFAULT_STATE,
    ),
    null,
  );
});

test('motion.css: encloses fast-fade 8-item stagger, Layer 1->2 reveal, and tab transitions in prefers-reduced-motion', () => {
  const motionCss = readFileSync(resolve('src/styles/motion.css'), 'utf8');

  assert.match(motionCss, /@media\s*\(prefers-reduced-motion:\s*no-preference\)/);
  assert.match(motionCss, /@media\s*\(prefers-reduced-motion:\s*reduce\)/);
  assert.match(motionCss, /animation-duration:\s*145ms;/);
  assert.match(motionCss, /cubic-bezier\(0\.2,\s*0\.8,\s*0\.2,\s*1\)/);
  assert.match(motionCss, /\[data-stagger-slot="0"\]/);
  assert.match(motionCss, /\[data-stagger-slot="7"\]/);
  assert.doesNotMatch(motionCss, /\[data-stagger-slot="8"\]/);
  assert.match(motionCss, /\.archival-disclosure/);
  assert.match(motionCss, /grid-template-rows:\s*1fr;/);
});

test('WCAG AA contrast audit (>= 4.5:1) across Light, Dark, Dawn, and Dusk palettes', () => {
  const indexCss = readFileSync(resolve('src/index.css'), 'utf8');
  const themes: Array<{name: string; regex: RegExp}> = [
    {name: 'light', regex: /:root\s*\{([\s\S]*?)\n\}/},
    {name: 'dark', regex: /:root\[data-theme="dark"\]\s*\{([\s\S]*?)\n\}/},
    {name: 'dawn', regex: /:root\[data-theme="dawn"\]\s*\{([\s\S]*?)\n\}/},
    {name: 'dusk', regex: /:root\[data-theme="dusk"\]\s*\{([\s\S]*?)\n\}/},
  ];

  for (const theme of themes) {
    const vars = extractThemeVars(indexCss, theme.regex);
    const pairs: Array<[string, string, string]> = [
      ['body text on bg', vars['--mc-fg'], vars['--mc-bg']],
      ['body text on surface', vars['--mc-fg'], vars['--mc-surface']],
      ['secondary text on surface', vars['--mc-fg-secondary'], vars['--mc-surface']],
      ['muted text on bg', vars['--mc-fg-muted'], vars['--mc-bg']],
      ['muted text on surface', vars['--mc-fg-muted'], vars['--mc-surface']],
      ['accent button text', vars['--mc-accent-fg'], vars['--mc-accent']],
      ['danger button text', vars['--mc-danger-fg'], vars['--mc-danger']],
      ['removed diff badge', vars['--mc-danger'], vars['--mc-danger-surface']],
      ['added diff badge', vars['--mc-success'], vars['--mc-success-surface']],
      ['warning badge', vars['--mc-warning'], vars['--mc-warning-surface']],
      ['monochrome focus ring on bg', vars['--mc-focus'], vars['--mc-bg']],
    ];

    for (const [label, fg, bg] of pairs) {
      assert.ok(fg && bg, `Missing token for ${theme.name} / ${label}`);
      const ratio = contrastRatio(fg, bg);
      assert.ok(
        ratio >= 4.5,
        `[${theme.name}] ${label} (${fg} on ${bg}) contrast ${ratio.toFixed(2)}:1 is below 4.5:1`,
      );
    }
  }
});

test('accessibility controls expose aria-label and verify-ui.ps1 is pure ASCII', () => {
  const proposalCard = readFileSync(resolve('src/components/ProposalCard.tsx'), 'utf8');
  const historyPage = readFileSync(resolve('src/pages/History.tsx'), 'utf8');
  const syncBar = readFileSync(resolve('src/components/SyncStatusBar.tsx'), 'utf8');
  const verifyScript = readFileSync(resolve('scripts/verify-ui.ps1'), 'utf8');

  assert.match(proposalCard, /aria-label=\{`Approve proposal:/);
  assert.match(proposalCard, /aria-label=\{`Skip proposal:/);
  assert.match(proposalCard, /Edit proposal:/);
  assert.match(historyPage, /aria-label=\{`Rollback Batch #\$\{batch\.id\}`\}/);
  assert.match(syncBar, /aria-label="Trigger Jellyfin library scan"/);
  assert.doesNotMatch(verifyScript, /[^\x00-\x7F]/, 'scripts/verify-ui.ps1 must be pure ASCII');
});
