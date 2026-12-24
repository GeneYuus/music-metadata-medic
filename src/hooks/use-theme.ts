import {useCallback, useEffect, useState} from 'react';
import {
  resolveSolarTwilight,
  type ResolvedTheme,
  type ThemeMode,
} from '../lib/tokens';

const STORAGE_KEY = 'mc-theme-mode';
const VALID_MODES = new Set<ThemeMode>([
  'light',
  'dark',
  'dawn',
  'dusk',
  'system',
  'twilight',
]);

function readInitialMode(): ThemeMode {
  if (typeof window === 'undefined') return 'light';
  try {
    const stored = window.localStorage.getItem(STORAGE_KEY) as ThemeMode | null;
    if (stored && VALID_MODES.has(stored)) {
      return stored;
    }
  } catch {
    // Ignore storage access failures in restricted contexts
  }
  return 'light';
}

function resolveMode(mode: ThemeMode): ResolvedTheme {
  if (mode === 'system') {
    if (
      typeof window !== 'undefined' &&
      window.matchMedia &&
      window.matchMedia('(prefers-color-scheme: dark)').matches
    ) {
      return 'dark';
    }
    return 'light';
  }
  if (mode === 'twilight') {
    return resolveSolarTwilight(new Date());
  }
  return mode;
}

function applyThemeToDom(mode: ThemeMode, resolved: ResolvedTheme): void {
  if (typeof document === 'undefined') return;
  const root = document.documentElement;
  root.setAttribute('data-theme', resolved);
  root.setAttribute('data-theme-mode', mode);
  if (resolved === 'dark' || resolved === 'dusk') {
    root.classList.add('dark');
    root.style.colorScheme = 'dark';
  } else {
    root.classList.remove('dark');
    root.style.colorScheme = 'light';
  }
}

export function useTheme() {
  const [mode, setModeState] = useState<ThemeMode>(readInitialMode);
  const [resolvedTheme, setResolvedTheme] = useState<ResolvedTheme>(() =>
    resolveMode(readInitialMode()),
  );

  const setMode = useCallback((nextMode: ThemeMode) => {
    setModeState(nextMode);
    const nextResolved = resolveMode(nextMode);
    setResolvedTheme(nextResolved);
    applyThemeToDom(nextMode, nextResolved);
    try {
      window.localStorage.setItem(STORAGE_KEY, nextMode);
    } catch {
      // Ignore storage quota errors
    }
  }, []);

  useEffect(() => {
    const sync = () => {
      const nextResolved = resolveMode(mode);
      setResolvedTheme(nextResolved);
      applyThemeToDom(mode, nextResolved);
    };

    sync();

    if (mode === 'system' && typeof window.matchMedia === 'function') {
      const media = window.matchMedia('(prefers-color-scheme: dark)');
      media.addEventListener('change', sync);
      return () => media.removeEventListener('change', sync);
    }

    if (mode === 'twilight') {
      const timer = window.setInterval(sync, 60_000);
      return () => window.clearInterval(timer);
    }

    return undefined;
  }, [mode]);

  return {mode, resolvedTheme, setMode};
}
