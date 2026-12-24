import {
  BLURS,
  BREAKPOINTS,
  COLORS,
  FONT_SIZES,
  FONTS,
  RADII,
  SHADOWS,
  SPACE,
} from '@aredotna/tokens';

export type ResolvedTheme = 'light' | 'dark' | 'dawn' | 'dusk';
export type ThemeMode = ResolvedTheme | 'system' | 'twilight';

export const THEME_MODES: ReadonlyArray<{
  value: ThemeMode;
  label: string;
  description: string;
}> = [
  {value: 'light', label: 'Light', description: 'Crisp white archival canvas'},
  {value: 'dark', label: 'Dark', description: 'Pure obsidian monochrome'},
  {value: 'dawn', label: 'Dawn', description: 'Warm stone morning palette'},
  {value: 'dusk', label: 'Dusk', description: 'Deep twilight violet slate'},
  {value: 'system', label: 'System', description: 'Follow OS appearance'},
  {
    value: 'twilight',
    label: 'Twilight',
    description: 'Shift across dawn, light, dusk, and dark by time of day',
  },
];

export const ARE_NA_TOKENS = {
  colors: COLORS,
  space: SPACE,
  fontSizes: FONT_SIZES,
  radii: RADII,
  breakpoints: BREAKPOINTS,
  fonts: FONTS,
  shadows: SHADOWS,
  blurs: BLURS,
} as const;

export function resolveSolarTwilight(date: Date = new Date()): ResolvedTheme {
  const minutes = date.getHours() * 60 + date.getMinutes();
  if (minutes >= 330 && minutes < 480) return 'dawn';
  if (minutes >= 480 && minutes < 1050) return 'light';
  if (minutes >= 1050 && minutes < 1200) return 'dusk';
  return 'dark';
}
