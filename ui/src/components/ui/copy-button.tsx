import { t } from '@lingui/core/macro';
import { copyToClipboard } from '@sdk';
import { cn } from '@src/lib/utils';
import { Check, Copy, type LucideIcon } from 'lucide-react';
import { forwardRef, useCallback, useState, type ButtonHTMLAttributes, type ReactNode } from 'react';

const COPIED_MS = 1500;

/**
 * "Copied" flash state, for the few surfaces that cannot be a `<CopyButton>`
 * (a menu item, a chip). `flash` alone is for a clipboard write done elsewhere (an image, a hook).
 */
export function useCopied(): {
  copied: boolean;
  copy: (value: string) => Promise<void>;
  flash: () => void;
} {
  const [copied, setCopied] = useState(false);

  const flash = useCallback(() => {
    setCopied(true);
    window.setTimeout(() => setCopied(false), COPIED_MS);
  }, []);

  const copy = useCallback(
    async (value: string) => {
      // A refused clipboard has already raised its own error: never claim "Copied" over it.
      if (await copyToClipboard(value)) flash();
    },
    [flash],
  );

  return { copied, copy, flash };
}

interface CopyButtonProps extends Omit<ButtonHTMLAttributes<HTMLButtonElement>, 'value' | 'type'> {
  /** Text to copy, or a getter for content that is only known at click time. */
  value: string | (() => string);
  testId?: string;
  /** Idle-state glyph. Defaults to the clipboard; `null` for a text-only button. */
  icon?: LucideIcon | null;
  iconClassName?: string;
  /** Text after the glyph. */
  label?: ReactNode;
  /** Content rendered BEFORE the glyph (e.g. the path in a path row). */
  children?: ReactNode;
  /** For copy buttons sitting inside a clickable row. */
  stopPropagation?: boolean;
}

/**
 * The one copy button. A click replaces its glyph and label with "✓ Copied" for
 * a moment, then they come back — the same on every surface, so callers style
 * the idle button only and never add a toast.
 */
export const CopyButton = forwardRef<HTMLButtonElement, CopyButtonProps>(function CopyButton(
  {
    value,
    testId,
    className,
    title,
    icon: Idle = Copy,
    iconClassName = 'h-3 w-3',
    label,
    children,
    stopPropagation = false,
    onClick,
    'aria-label': ariaLabel = title,
    ...rest
  },
  ref,
) {
  const { copied, copy } = useCopied();

  return (
    <button
      {...rest}
      ref={ref}
      type="button"
      onClick={(e) => {
        if (stopPropagation) e.stopPropagation();
        onClick?.(e);
        void copy(typeof value === 'function' ? value() : value);
      }}
      title={title}
      aria-label={copied ? t`Copied` : ariaLabel}
      data-testid={testId}
      // While copied: a fixed-size icon button grows to fit the word, and a hover-revealed one stays visible.
      className={cn('flex items-center gap-1', className, copied && 'w-auto opacity-100')}
    >
      {children}
      {copied ? (
        <>
          <Check className={cn(iconClassName, 'shrink-0 text-green-500 opacity-100')} />
          <span className={cn('whitespace-nowrap', label === undefined && 'text-[11px] leading-none')}>{t`Copied`}</span>
        </>
      ) : (
        <>
          {Idle && <Idle className={cn(iconClassName, 'shrink-0')} />}
          {label}
        </>
      )}
    </button>
  );
});
