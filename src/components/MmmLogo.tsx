import {cn} from '../lib/utils';

export interface MmmLogoProps {
  /** Render the standalone fused MMM mark or the full lockup with tight-tracked wordmark */
  variant?: 'mark' | 'lockup';
  /** Height of the monogram in pixels; width scales proportionally to the 64:24 viewBox */
  size?: number;
  className?: string;
  /** Accessible label for standalone usage; omit when wrapped inside an already labeled link */
  label?: string;
}

/**
 * Pure typographic merged MMM monogram (Are.na / Swiss architectural ligature).
 * Three M letterforms fused via shared vertical spines (|\/|\/|\/|), rendered
 * strictly in monochrome currentColor for zero-hack parity across Light, Dark, Dawn, and Dusk.
 */
export function MmmLogo({
  variant = 'mark',
  size = 22,
  className,
  label,
}: MmmLogoProps) {
  const width = Math.round((size * 64) / 24);
  const svgMark = (
    <svg
      xmlns="http://www.w3.org/2000/svg"
      viewBox="0 0 64 24"
      width={width}
      height={size}
      fill="none"
      aria-hidden={variant === 'lockup' || !label ? true : undefined}
      aria-label={variant === 'mark' && label ? label : undefined}
      role={variant === 'mark' && label ? 'img' : undefined}
      className="block shrink-0 text-current"
    >
      <g
        stroke="currentColor"
        strokeWidth="2.4"
        strokeLinecap="butt"
        strokeLinejoin="miter"
        strokeMiterlimit="4"
      >
        <path d="M5 3V21M23 3V21M41 3V21M59 3V21" />
        <path d="M5 4.4L14 16.2L23 4.4" />
        <path d="M23 4.4L32 16.2L41 4.4" />
        <path d="M41 4.4L50 16.2L59 4.4" />
      </g>
    </svg>
  );

  if (variant === 'mark') {
    return (
      <span className={cn('inline-flex items-center text-foreground', className)}>
        {svgMark}
      </span>
    );
  }

  return (
    <span
      className={cn(
        'inline-flex items-center gap-2.5 text-foreground whitespace-nowrap shrink-0',
        className,
      )}
    >
      {svgMark}
      <span className="text-[14px] font-semibold tracking-[-0.025em] leading-none">
        Music Metadata Medic
      </span>
    </span>
  );
}
