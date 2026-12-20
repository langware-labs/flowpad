import { Card } from '@src/components/ui/card';
import { Label } from '@src/components/ui/label';
import { Tooltip, TooltipContent, TooltipTrigger } from '@src/components/ui/tooltip';
import { Trans } from '@lingui/react/macro';
import { ChevronDown, ChevronRight, CircleHelp } from 'lucide-react';
import { ReactNode, useState } from 'react';

/**
 * Shared settings-row layout used by the Preferences screen and the account
 * Settings dialog so both read as one consistent surface: a grouped card of rows,
 * each binding its control to its label.
 */

/**
 * A grouped settings card — a bordered, translucent container whose direct children
 * ({@link SettingRow}) are separated by hairline dividers.
 */
export function SettingsCard({ children, className }: { children: ReactNode; className?: string }) {
  return (
    <Card
      className={`divide-y divide-border/60 overflow-hidden border-border/70 bg-card/30 shadow-sm ${className ?? ''}`}
    >
      {children}
    </Card>
  );
}

/**
 * One settings row inside a {@link SettingsCard}. By default the control sits in a
 * tight right column beside its label (toggles, selects, numbers, short inputs);
 * `block` stacks a full-width control under the label (multi-line editors). The whole
 * row shares one hover surface so the control always reads as part of its label.
 *
 * `label`/`description` accept any node, so both plain strings (registry prefs) and
 * `<Trans>` elements (the i18n'd account settings) work.
 */
export function SettingRow({
  label,
  description,
  htmlFor,
  control,
  block = false,
}: {
  label: ReactNode;
  description?: ReactNode;
  htmlFor?: string;
  control: ReactNode;
  block?: boolean;
}) {
  const header = (
    <div className="min-w-0">
      <Label htmlFor={htmlFor} className="cursor-pointer text-sm font-medium text-foreground">
        {label}
      </Label>
      {description && <p className="mt-1 text-xs leading-relaxed text-muted-foreground">{description}</p>}
    </div>
  );

  if (block) {
    return (
      <div className="flex flex-col gap-3 px-5 py-4 transition-colors hover:bg-muted/30">
        {header}
        {control}
      </div>
    );
  }
  return (
    <div className="flex items-center justify-between gap-6 px-5 py-4 transition-colors hover:bg-muted/30">
      {header}
      <div className="flex shrink-0 items-center">{control}</div>
    </div>
  );
}

/** A titled group of compact rows ({@link SettingsLine}): the settings of an agent or of a deployment. */
export function SettingsGroup({ title, children, testId }: { title: ReactNode; children: ReactNode; testId?: string }) {
  return (
    <section className="flex flex-col" data-testid={testId}>
      <h3 className="mb-1 text-sm font-semibold">{title}</h3>
      <div className="flex flex-col divide-y rounded-md border">{children}</div>
    </section>
  );
}

/** The "?" beside a label: what the setting does, on hover or focus, instead of a paragraph under it. */
export function HelpTip({ children }: { children: string }) {
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <button type="button" aria-label={children} className="inline-flex text-muted-foreground hover:text-foreground">
          <CircleHelp className="h-3.5 w-3.5" aria-hidden />
        </button>
      </TooltipTrigger>
      <TooltipContent className="max-w-xs">{children}</TooltipContent>
    </Tooltip>
  );
}

/**
 * One compact row of a {@link SettingsGroup}: a label (with its "?" help and a quiet second line) and its controls
 * at the end. `below` is a full-width part under them — a text area, an open editor.
 */
export function SettingsLine({
  label,
  help,
  sub,
  children,
  below,
  testId,
}: {
  label: ReactNode;
  help?: string;
  sub?: ReactNode;
  children?: ReactNode;
  below?: ReactNode;
  testId?: string;
}) {
  return (
    <div className="px-3 py-2.5" data-testid={testId}>
      <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-1.5 text-sm">
            {label}
            {help && <HelpTip>{help}</HelpTip>}
          </div>
          {sub && <div className="text-xs text-muted-foreground">{sub}</div>}
        </div>
        {children && <div className="flex shrink-0 flex-wrap items-center justify-end gap-2">{children}</div>}
      </div>
      {below && <div className="mt-1.5">{below}</div>}
    </div>
  );
}

/** What is rarely changed, folded under one "Advanced" line that says what is in it. */
export function AdvancedSettings({ hint, children }: { hint: string; children: ReactNode }) {
  const [open, setOpen] = useState(false);
  const Chevron = open ? ChevronDown : ChevronRight;
  return (
    <>
      <button
        type="button"
        aria-expanded={open}
        onClick={() => setOpen(!open)}
        className="flex items-center gap-2 self-start rounded-md py-1 text-sm font-semibold"
        data-testid="advanced-settings"
      >
        <Chevron className={open ? 'h-4 w-4' : 'h-4 w-4 rtl:-scale-x-100'} aria-hidden />
        <Trans>Advanced</Trans>
        {!open && <span className="text-xs font-normal text-muted-foreground">{hint}</span>}
      </button>
      {open && <div className="flex flex-col gap-5">{children}</div>}
    </>
  );
}
