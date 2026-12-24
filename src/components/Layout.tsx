import {MotionConfig} from 'motion/react';
import type {ReactNode} from 'react';
import {cn} from '../lib/utils';

interface LayoutProps {
  header: ReactNode;
  footer?: ReactNode;
  children: ReactNode;
  mainClassName?: string;
}

/**
 * Unified archival layout shell locking the sticky top bar, main workspace canvas,
 * and sticky downstream sync rail to the exact same --content-max-width and --page-gutter.
 */
export function Layout({
  header,
  footer,
  children,
  mainClassName,
}: LayoutProps) {
  return (
    <MotionConfig reducedMotion="user">
      <div
        id="top"
        className="flex min-h-screen flex-col bg-background text-foreground"
      >
        {header}

        <main
          className={cn(
            'archival-rail flex-1 py-6 sm:py-7 space-y-6',
            mainClassName,
          )}
        >
          {children}
        </main>

        {footer}
      </div>
    </MotionConfig>
  );
}
