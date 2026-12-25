import {useCallback, useEffect, useState} from 'react';

export type FluentThemeMode = 'dark' | 'light';

const STORAGE_KEY = 'mm-fluent-theme';

function readInitialTheme(): FluentThemeMode {
  if (typeof window === 'undefined') return 'dark';
  try {
    const stored = window.localStorage.getItem(STORAGE_KEY);
    if (stored === 'light' || stored === 'dark') {
      return stored;
    }
  } catch {
    // ignore storage failures
  }
  return 'dark';
}

function applyThemeToDom(theme: FluentThemeMode): void {
  if (typeof document === 'undefined') return;
  const root = document.documentElement;
  root.setAttribute('data-theme', theme);
  root.setAttribute('data-theme-mode', theme);
  if (theme === 'dark') {
    root.classList.add('dark');
    root.style.colorScheme = 'dark';
  } else {
    root.classList.remove('dark');
    root.style.colorScheme = 'light';
  }
}

export function useTheme() {
  const [mode, setModeState] = useState<FluentThemeMode>(readInitialTheme);

  const setMode = useCallback((next: FluentThemeMode) => {
    setModeState(next);
    applyThemeToDom(next);
    try {
      window.localStorage.setItem(STORAGE_KEY, next);
    } catch {
      // ignore storage quota errors
    }
  }, []);

  const toggleTheme = useCallback(() => {
    setMode(mode === 'dark' ? 'light' : 'dark');
  }, [mode, setMode]);

  useEffect(() => {
    applyThemeToDom(mode);
  }, [mode]);

  return {
    mode,
    resolvedTheme: mode,
    setMode,
    toggleTheme,
  };
}
