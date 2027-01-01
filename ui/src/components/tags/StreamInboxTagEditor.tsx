import type { ReactNode } from 'react';
import { Trans, useLingui } from '@lingui/react/macro';
import { Check, ChevronDown, Plus, X } from 'lucide-react';
import { ColorPicker } from '@src/components/ui/color-picker';
import { IconGrid } from '@src/components/ui/icon-picker';
import { Popover, PopoverClose, PopoverContent, PopoverTrigger } from '@src/components/ui/popover';
import { lucideByName } from '@src/lib/lucide-by-name';
import { humanizeType } from '@src/utils/humanize';
import { MakeTagIcon, TagDescription, TagMark, TagTitle, type TagDraft } from './quick/TagEditForm';
import { leaf } from './tag-browser-model';
import { NoDescription } from './TagTree';
import './StreamInboxTagEditor.css';

const palette = [
  { token: 'Blue', hex: '#3b82f6' },
  { token: 'Violet', hex: '#8b5cf6' },
  { token: 'Pink', hex: '#db2777' },
  { token: 'Red', hex: '#ef4444' },
  { token: 'Orange', hex: '#f97316' },
  { token: 'Amber', hex: '#eab308' },
  { token: 'Green', hex: '#22c55e' },
  { token: 'Teal', hex: '#14b8a6' },
  { token: 'Gray', hex: '#a1a1aa' },
];

function Badge({ name }: { name: string }) {
  const Icon = lucideByName(name);
  return (
    <>
      <Icon className="size-4" />
      {leaf(name)
        .replaceAll('-', ' ')
        .replace(/([a-z])([A-Z])/g, (_, a, b) => a + ' ' + b.toLowerCase())}
    </>
  );
}

type EditorProps = {
  name: string;
  /** The tag's row; absent before its first save. */
  id?: string;
  /** The classifier can put messages on it. */
  classified: boolean;
  draft: TagDraft;
  onChange: (next: TagDraft) => void;
  picking: boolean;
  onPicking: (open: boolean) => void;
  editable: boolean;
  dirty: boolean;
  saving: boolean;
  saved: boolean;
  onSave: () => void;
  onCancel: () => void;
  menu: ReactNode;
};

export function StreamInboxTagEditor({
  name,
  id,
  classified,
  draft,
  onChange,
  picking,
  onPicking,
  editable,
  dirty,
  saving,
  saved,
  onSave,
  onCancel,
  menu,
}: EditorProps) {
  const { t } = useLingui();
  return (
    <form
      className="stream-inbox-tag-editor"
      data-testid="stream-inbox-tag-editor"
      onSubmit={(e) => {
        e.preventDefault();
        if (dirty && !saving && !picking) onSave();
      }}
    >
      <div className="flex items-center gap-4">
        <TagMark tag={draft} />
        <div className="min-w-0 flex-1">
          <TagTitle
            readOnly={!editable || saving}
            draft={draft}
            onChange={onChange}
            fallback={humanizeType(leaf(name))}
            testId="stream-inbox-tag-title"
          />
          <code dir="ltr" data-testid="stream-inbox-tag-path">
            {name}
          </code>
          {dirty && (
            <span className="ms-1 text-primary" data-testid="stream-inbox-tag-unsaved">
              ●
            </span>
          )}
          {classified && !draft.description.trim() && (
            <div className="mt-1">
              <NoDescription />
            </div>
          )}
        </div>
        {menu}
      </div>
      <fieldset className="stream-inbox-tag-appearance" disabled={!editable || saving}>
        <div className="flex flex-wrap items-center gap-3">
          <span>
            <Trans>Color</Trans>
          </span>
          <div className="flex items-center gap-2" style={{ color: draft.color ?? undefined }}>
            <ColorPicker
              size="sm"
              value={draft.color}
              onChange={(color) => onChange({ ...draft, color })}
              allowNone={false}
              palette={palette}
            />
            <label data-custom={!!draft.color && palette.every(({ hex }) => hex !== draft.color)}>
              <input
                type="color"
                aria-label={t`Custom color`}
                data-testid="stream-inbox-tag-color"
                value={draft.color || palette[0].hex}
                onChange={(e) => onChange({ ...draft, color: e.target.value })}
              />
            </label>
          </div>
        </div>
        <div className="flex items-center gap-3">
          <span>
            <Trans>Icon</Trans>
          </span>
          <Popover open={picking} onOpenChange={onPicking}>
            <PopoverTrigger data-testid="stream-inbox-tag-icon" aria-label={t`Icon`}>
              {draft.iconKey ? (
                <Badge name={draft.iconKey} />
              ) : (
                <>
                  <Plus />
                  <Trans>Choose icon</Trans>
                </>
              )}
              <ChevronDown />
            </PopoverTrigger>
            <PopoverContent
              align="end"
              sideOffset={8}
              className="w-[316px] space-y-3 rounded-xl p-3"
              aria-label={t`Choose an icon`}
            >
              <h3 className="text-sm font-semibold">
                <Trans>Icon</Trans>
              </h3>
              <IconGrid
                value={draft.iconKey}
                onChange={(iconKey) => {
                  onChange({ ...draft, iconKey });
                  onPicking(false);
                }}
                action={<MakeTagIcon id={id} dirty={dirty} />}
              />
              <PopoverClose aria-label={t`Cancel`} className="absolute end-3 top-0">
                <X className="size-4" />
              </PopoverClose>
            </PopoverContent>
          </Popover>
        </div>
      </fieldset>
      <TagDescription
        readOnly={!editable || saving}
        asks={t`When does a message belong here?`}
        draft={draft}
        onChange={onChange}
        testId="stream-inbox-tag-description"
      />
      <div className="mt-3.5 flex items-center gap-2">
        <button type="submit" disabled={!dirty || saving} data-testid="stream-inbox-tag-save">
          <Trans>Save</Trans>
        </button>
        {dirty && (
          <button type="button" disabled={saving} onClick={onCancel} data-testid="stream-inbox-tag-cancel">
            <Trans>Cancel</Trans>
          </button>
        )}
        {saved && !dirty && (
          <span
            role="status"
            className="flex items-center gap-1 text-xs text-emerald-700 dark:text-emerald-400"
            data-testid="stream-inbox-tag-saved"
          >
            <Check />
            <Trans>Saved</Trans>
          </span>
        )}
      </div>
    </form>
  );
}
