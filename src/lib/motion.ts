import type {Transition, Variants} from 'motion/react';

/**
 * Stationary opacity-only motion presets matching loc.al / Are.na discipline.
 * Zero spatial translation, zero springs.
 */
export const FADE_EASE = [0.2, 0.8, 0.2, 1] as const;

export const FADE_FAST: Transition = {
  duration: 0.145,
  ease: FADE_EASE,
};

export const FADE_STANDARD: Transition = {
  duration: 0.165,
  ease: FADE_EASE,
};

export const FADE_SLOW: Transition = {
  duration: 0.185,
  ease: FADE_EASE,
};

export const fadeVariants: Variants = {
  initial: {opacity: 0},
  animate: {opacity: 1, transition: FADE_STANDARD},
  exit: {opacity: 0, transition: FADE_FAST},
};

export const disclosureFadeVariants: Variants = {
  initial: {opacity: 0},
  animate: {opacity: 1, transition: FADE_SLOW},
  exit: {opacity: 0, transition: FADE_FAST},
};

export const backdropScrimVariants: Variants = {
  initial: {opacity: 0},
  animate: {opacity: 1, transition: FADE_FAST},
  exit: {opacity: 0, transition: FADE_FAST},
};

export const glassModalVariants: Variants = {
  initial: {opacity: 0},
  animate: {opacity: 1, transition: FADE_STANDARD},
  exit: {opacity: 0, transition: FADE_FAST},
};

