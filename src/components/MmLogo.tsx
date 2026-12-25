import {cn} from '../lib/utils';

export interface MmLogoProps {
  /** Render the standalone fused MM mark or the full lockup with Media Medic wordmark */
  variant?: 'mark' | 'lockup';
  /** Height of the monogram in pixels; width scales proportionally to the 46:24 viewBox */
  size?: number;
  className?: string;
  /** Accessible label for standalone usage; omit when wrapped inside an already labeled link */
  label?: string;
}

/**
 * Pure typographic merged MM monogram (architectural ligature).
 * Two M letterforms fused via a shared center vertical spine (|\/|\/|), rendered
 * strictly in monochrome currentColor for crisp parity across Light, Dark, Dawn, and Dusk.
 */
export function MmLogo({
  variant = 'mark',
  size = 22,
  className,
  label,
}: MmLogoProps) {
  const width = Math.round((size * 46) / 24);
  const svgMark = (
    <svg
      xmlns="http://www.w3.org/2000/svg"
      viewBox="0 0 46 24"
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
        <path d="M5 3V21M23 3V21M41 3V21" />
        <path d="M5 4.4L14 16.2L23 4.4" />
        <path d="M23 4.4L32 16.2L41 4.4" />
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
        Media Medic
      </span>
    </span>
  );
}
