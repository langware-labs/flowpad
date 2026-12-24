import { useMobileLayout } from '@src/hooks/use-mobile';
import { t } from '@lingui/core/macro';
import { PrefDataType, PrefInfo, PrefOption, soundService } from '@sdk';
import { usePreference } from '@src/hooks/use-preference';
import { translatePrefDescription, translatePrefLabel, translatePrefOptionLabel } from '@src/i18n/pref-labels';
import { SettingRow } from '@src/components/settings/settings-card';
import { Input } from '@src/components/ui/input';
import { Textarea } from '@src/components/ui/textarea';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@src/components/ui/select';
import { Switch } from '@src/components/ui/switch';
import { NOTIFICATION_SOUNDS } from '@src/assets/sounds/notification/manifest';
import { setLocale, useLocale, useSupportedLocales } from '@src/contexts/locale-context';
import { Play } from 'lucide-react';
import { useEffect, useMemo, useState } from 'react';

/**
 * Resolve a pref's selectable options. Static `options` win; `optionsSource`
 * pulls a ui-layer list (e.g. the Vite-glob notification-sound manifest, which
 * can't live in the SDK) and carries a previewUrl for the play affordance.
 */
function resolveOptions(info: PrefInfo): PrefOption[] {
  // Static labels are registry English; swap in the localized wording where the
  // i18n layer has one (unmapped options keep the registry's text).
  if (info.options) {
    return info.options.map((o) => ({ ...o, label: translatePrefOptionLabel(info.key, o.value, o.label) }));
  }
  if (info.optionsSource === 'notification_sounds') {
    return NOTIFICATION_SOUNDS.map((s) => ({ value: s.key, label: s.displayName, previewUrl: s.url }));
  }
  return [];
}

/**
 * A single registry-driven preference control: the right input for the pref's
 * `dataType`, wired to {@link usePreference}, rendered as a shared {@link SettingRow}.
 */
export function PrefControl({ info }: { info: PrefInfo }) {
  const mobile = useMobileLayout();
  const [value, setValue] = usePreference<unknown>(info.key);
  const id = `pref-${info.key}`;
  const row = (control: React.ReactNode, block = false) => (
    <SettingRow
      label={translatePrefLabel(info.key, info.label)}
      description={translatePrefDescription(info.key, info.description)}
      htmlFor={id}
      control={control}
      block={block || (mobile && info.dataType !== PrefDataType.BOOL)}
    />
  );

  switch (info.dataType) {
    case PrefDataType.BOOL:
      return row(<Switch id={id} checked={value === true} onCheckedChange={(checked) => setValue(checked === true)} />);

    case PrefDataType.STRING: {
      if (info.optionsSource === 'locales') return row(<LocaleSelectControl id={id} />);
      // dataType STRING ⇒ the stored value is a string (coerced by the store).
      const strValue = (value ?? '') as string;
      const options = resolveOptions(info);
      return row(
        options.length > 0 ? (
          <SelectControl id={id} options={options} value={strValue} onChange={setValue} />
        ) : (
          <Input id={id} value={strValue} onChange={(e) => setValue(e.target.value)} className="h-9 w-56" />
        ),
      );
    }

    case PrefDataType.NUMBER:
      return row(
        <Input
          id={id}
          type="number"
          value={Number(value ?? 0)}
          onChange={(e) => setValue(e.target.value === '' ? 0 : Number(e.target.value))}
          className="h-9 w-28 text-end tabular-nums"
        />,
      );

    case PrefDataType.JSON:
      return row(<JsonControl id={id} value={value} onChange={setValue} />, true);

    default:
      return null;
  }
}

/**
 * Every supported locale, whatever the user's OS languages. Goes through
 * `setLocale` — not a bare preference write — so a choice made here records
 * onto the current project and the recents exactly like the footer switch;
 * a bare write would be undone by the next project's own language.
 */
function LocaleSelectControl({ id }: { id: string }) {
  const active = useLocale();
  const options = useSupportedLocales().map((l) => ({
    value: l.code,
    label: l.nativeName === l.englishName ? l.nativeName : `${l.nativeName} · ${l.englishName}`,
  }));
  return <SelectControl id={id} options={options} value={active} onChange={(code) => void setLocale(code)} />;
}

/** Select with an optional per-option audio preview button. Sits in the right column. */
function SelectControl({
  id,
  options,
  value,
  onChange,
}: {
  id: string;
  options: PrefOption[];
  value: string;
  onChange: (v: string) => void;
}) {
  const hasPreview = options.some((o) => o.previewUrl);
  return (
    <div className="flex items-center gap-1.5">
      <Select value={value} onValueChange={onChange}>
        <SelectTrigger id={id} className="h-9 w-56">
          <SelectValue />
        </SelectTrigger>
        <SelectContent>
          {options.map((o) => (
            <SelectItem key={o.value} value={o.value}>
              {o.label}
            </SelectItem>
          ))}
        </SelectContent>
      </Select>
      {hasPreview && (
        <button
          type="button"
          onClick={() => {
            const url = options.find((o) => o.value === value)?.previewUrl;
            if (url) void soundService.play(url);
          }}
          className="flex h-9 w-9 shrink-0 items-center justify-center rounded-md border border-border/60 text-muted-foreground transition-colors hover:border-border hover:bg-accent hover:text-foreground"
          title={t`Preview`}
          aria-label={t`Preview sound`}
        >
          <Play className="h-3.5 w-3.5" />
        </button>
      )}
    </div>
  );
}

/**
 * JSON textarea. Edits stay local until they parse; invalid JSON shows an inline
 * error and does NOT write (so the store never holds an unparseable value).
 */
function JsonControl({ id, value, onChange }: { id: string; value: unknown; onChange: (v: unknown) => void }) {
  const serialized = useMemo(() => JSON.stringify(value ?? null, null, 2), [value]);
  const [draft, setDraft] = useState(serialized);
  const [error, setError] = useState<string | null>(null);

  // Re-sync the draft when the stored value changes externally (e.g. reload).
  useEffect(() => {
    setDraft(serialized);
    setError(null);
  }, [serialized]);

  return (
    <div className="flex flex-col gap-1.5">
      <Textarea
        id={id}
        value={draft}
        rows={6}
        className={`font-mono text-xs leading-relaxed ${error ? 'border-red-500/60 focus-visible:ring-red-500/40' : ''}`}
        onChange={(e) => {
          const text = e.target.value;
          setDraft(text);
          try {
            const parsed = JSON.parse(text);
            setError(null);
            onChange(parsed);
          } catch {
            setError(t`Invalid JSON — not saved`);
          }
        }}
      />
      {error && <span className="text-xs font-medium text-red-500">{error}</span>}
    </div>
  );
}
