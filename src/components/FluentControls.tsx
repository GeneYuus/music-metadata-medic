import {ChevronDown, type LucideIcon} from 'lucide-react';
import {useState, type ReactNode} from 'react';
import {cn} from '../lib/utils';

export interface FluentToggleSwitchProps {
  checked: boolean;
  onChange: (next: boolean) => void;
  label?: string;
  description?: string;
  disabled?: boolean;
  id?: string;
  className?: string;
}

export function FluentToggleSwitch({
  checked,
  onChange,
  label,
  description,
  disabled = false,
  id,
  className,
}: FluentToggleSwitchProps) {
  return (
    <div className={cn('flex items-center justify-between gap-3', className)}>
      {(label || description) && (
        <div className="min-w-0">
          {label && (
            <label
              htmlFor={id}
              onClick={() => !disabled && onChange(!checked)}
              className={cn(
                'block text-[13px] font-medium text-foreground leading-snug',
                !disabled && 'cursor-pointer',
              )}
            >
              {label}
            </label>
          )}
          {description && (
            <p className="text-[12px] text-muted-foreground leading-snug mt-0.5">
              {description}
            </p>
          )}
        </div>
      )}
      <button
        id={id}
        type="button"
        role="switch"
        aria-checked={checked}
        aria-label={label || 'Toggle setting'}
        disabled={disabled}
        onClick={() => onChange(!checked)}
        className="fluent-switch"
      >
        <span className="fluent-switch-thumb" aria-hidden="true" />
      </button>
    </div>
  );
}

export interface FluentExpanderProps {
  title: string;
  subtitle?: string;
  badge?: ReactNode;
  icon?: LucideIcon;
  defaultOpen?: boolean;
  children: ReactNode;
  className?: string;
}

export function FluentExpander({
  title,
  subtitle,
  badge,
  icon: Icon,
  defaultOpen = false,
  children,
  className,
}: FluentExpanderProps) {
  const [open, setOpen] = useState(defaultOpen);
  return (
    <div className={cn('fluent-card overflow-hidden', className)}>
      <button
        type="button"
        aria-expanded={open}
        onClick={() => setOpen((prev) => !prev)}
        className="w-full flex items-center justify-between gap-3 px-4 py-3 text-left hover:bg-[var(--fluent-layer-1-hover)] transition-colors cursor-pointer"
      >
        <div className="flex items-center gap-3 min-w-0">
          {Icon && (
            <Icon className="h-4 w-4 text-muted-foreground shrink-0" aria-hidden="true" />
          )}
          <div className="min-w-0">
            <div className="text-[13px] font-semibold text-foreground truncate">{title}</div>
            {subtitle && (
              <div className="text-[12px] text-muted-foreground truncate mt-0.5">{subtitle}</div>
            )}
          </div>
        </div>
        <div className="flex items-center gap-2.5 shrink-0">
          {badge}
          <ChevronDown
            className={cn(
              'h-4 w-4 text-muted-foreground transition-transform duration-150',
              open && 'rotate-180',
            )}
            aria-hidden="true"
          />
        </div>
      </button>
      {open && (
        <div className="border-t border-border px-4 py-4 bg-[var(--fluent-canvas)]/35">
          {children}
        </div>
      )}
    </div>
  );
}

export interface SegmentedOption<T extends string> {
  id: T;
  label: string;
  count?: number;
}

export function FluentSegmentedControl<T extends string>({
  options,
  value,
  onChange,
  ariaLabel,
  className,
}: {
  options: Array<SegmentedOption<T>>;
  value: T;
  onChange: (next: T) => void;
  ariaLabel: string;
  className?: string;
}) {
  return (
    <div
      role="tablist"
      aria-label={ariaLabel}
      className={cn(
        'inline-flex flex-wrap items-center gap-1 p-1 rounded-[8px] border border-border bg-[var(--fluent-layer-1)]',
        className,
      )}
    >
      {options.map((opt) => {
        const active = value === opt.id;
        return (
          <button
            key={opt.id}
            type="button"
            role="tab"
            aria-selected={active}
            onClick={() => onChange(opt.id)}
            className={cn(
              'inline-flex items-center gap-1.5 px-3 py-1.5 text-[12px] font-medium rounded-[6px] whitespace-nowrap shrink-0 transition-colors cursor-pointer',
              active
                ? 'bg-[var(--fluent-accent)] text-[var(--fluent-accent-fg)] shadow-xs'
                : 'text-muted-foreground hover:text-foreground hover:bg-[var(--fluent-layer-1-hover)]',
            )}
          >
            <span>{opt.label}</span>
            {typeof opt.count === 'number' && (
              <span
                className={cn(
                  'fluent-tabular text-[11px] px-1.5 py-0.2 rounded-full',
                  active
                    ? 'bg-black/15 text-[var(--fluent-accent-fg)]'
                    : 'bg-[var(--fluent-layer-1-hover)] text-muted-foreground',
                )}
              >
                {opt.count}
              </span>
            )}
          </button>
        );
      })}
    </div>
  );
}

export type SemanticTone = 'success' | 'warning' | 'info' | 'danger' | 'neutral';

export function FluentStatusBadge({
  tone = 'neutral',
  children,
  className,
}: {
  tone?: SemanticTone;
  children: ReactNode;
  className?: string;
}) {
  const toneStyles: Record<SemanticTone, string> = {
    success:
      'bg-[var(--fluent-success-surface)] text-[var(--fluent-success)] border-[var(--fluent-success-border)]',
    warning:
      'bg-[var(--fluent-warning-surface)] text-[var(--fluent-warning)] border-[var(--fluent-warning-border)]',
    info: 'bg-[var(--fluent-info-surface)] text-[var(--fluent-info)] border-[var(--fluent-info-border)]',
    danger:
      'bg-[var(--fluent-danger-surface)] text-[var(--fluent-danger)] border-[var(--fluent-danger-border)]',
    neutral:
      'bg-[var(--fluent-layer-1)] text-muted-foreground border-border',
  };
  return (
    <span
      className={cn(
        'inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full border text-[11px] font-medium whitespace-nowrap shrink-0',
        toneStyles[tone],
        className,
      )}
    >
      {children}
    </span>
  );
}

export function FluentProgressBar({
  value,
  indeterminate = false,
  tone = 'info',
  className,
}: {
  value?: number;
  indeterminate?: boolean;
  tone?: 'info' | 'success' | 'warning' | 'danger';
  className?: string;
}) {
  const clamped = Math.max(0, Math.min(100, Number(value ?? 0)));
  const fillColor =
    tone === 'success'
      ? 'bg-[var(--fluent-success)]'
      : tone === 'warning'
        ? 'bg-[var(--fluent-warning)]'
        : tone === 'danger'
          ? 'bg-[var(--fluent-danger)]'
          : 'bg-[var(--fluent-accent)]';
  return (
    <div
      role="progressbar"
      aria-valuenow={indeterminate ? undefined : Math.round(clamped)}
      aria-valuemin={0}
      aria-valuemax={100}
      className={cn(
        'h-1.5 w-full overflow-hidden rounded-full bg-[var(--fluent-layer-1-hover)]',
        className,
      )}
    >
      {indeterminate ? (
        <div className={cn('h-full rounded-full fluent-progress-indeterminate', fillColor)} />
      ) : (
        <div
          className={cn('h-full rounded-full transition-all duration-150', fillColor)}
          style={{width: `${clamped}%`}}
        />
      )}
    </div>
  );
}
