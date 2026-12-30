import { createElement, useMemo, useState, type ComponentProps, type ReactNode, type SyntheticEvent } from 'react';
import { useLingui } from '@lingui/react/macro';
import {
  dataContext,
  dataManager,
  MessageAttachment,
  Project,
  QueryRequest,
  setOwnIcon,
  WebApp,
  type AnyEntity,
  type TypeId,
} from '@sdk';
import { AssetExchangeLine } from '@src/components/asset-exchange/AssetExchangeLine';
import { useAssetExchange } from '@src/components/asset-exchange/use-asset-exchange';
import { useAssetReadOnly } from '@src/components/assets/editor/read-only';
import { iconForType, labelForType } from '@src/components/graph-view/icons/iconRegistry';
import { IconColorPicker } from '@src/components/notes/IconColorPicker';
import type { NoteColorToken } from '@src/components/notes/note-palette';
import { IconGrid, IconPicker, WIDE_ICON_GRID } from '@src/components/ui/icon-picker';
import { Popover, PopoverContent, PopoverTrigger } from '@src/components/ui/popover';
import { useEntitiesQuery, useEntity } from '@src/hooks/entity-hooks';
import { iconColorFieldOf, iconFieldOf, useOwnIcon } from '@src/hooks/use-shown-types';
import { errorMessage } from '@src/lib/error-message';
import { isCustomIconName } from '@src/lib/lucide-by-name';
import { cn } from '@src/lib/utils';
import { MakeIconButton } from './MakeIconButton';

/** Assets nobody edits: the ones that come with Flowpad or with a plugin. */
const SHIPPED = ['system', 'plugin'];

/** In a row that opens on a click or on Enter, the icon and its picker keep both to themselves. */
const stop = (event: SyntheticEvent) => event.stopPropagation();

const keepsIconHere = (type: string) => dataContext.caps.localFiles && !!iconFieldOf(type);

/** Whether this thing can be given an icon here: its type keeps one, and what says it is ours to write. */
export function canSetIcon(entity: AnyEntity): boolean {
  if (!keepsIconHere(entity.getType())) return false;
  if (entity instanceof Project) return !entity.hidden; // it says its icon itself, not in a file
  const at = entity as { scope?: string | null; asset_ref?: string | null; remote?: boolean };
  // One that is only on the hub has no file here to say it.
  return !SHIPPED.includes(at.scope ?? '') && (!!at.asset_ref || !at.remote);
}

/** `canSetIcon` of the thing this page is about, which may be shown read-only. */
export function useCanSetIcon(typeId: TypeId | null | undefined): boolean {
  const readOnly = useAssetReadOnly();
  const { data: entity } = useEntity<AnyEntity>(typeId && !readOnly && keepsIconHere(typeId.type) ? typeId : null);
  return !readOnly && !!entity && canSetIcon(entity);
}

/** The icon of the thing this page is about: a button that changes it where it can be changed, else only the icon. */
export function PageIcon(picker: ComponentProps<typeof EntityIconPicker>) {
  return useCanSetIcon(picker.typeId) ? <EntityIconPicker {...picker} /> : picker.children;
}

/** The line that gets the icons this thing is drawn with, when they did not come along with it: the conversation it
 *  came from asks for them (docs/snippets/asset-exchange.md). */
function MissingIcons({ typeId, pack }: { typeId: TypeId; pack: string }) {
  const request = useMemo(
    () => new QueryRequest({ type: MessageAttachment.type, query: { asset_type: typeId.type }, name: `came:${typeId.type}` }),
    [typeId.type],
  );
  const { data } = useEntitiesQuery<MessageAttachment>(request);
  const from = data?.filter((row) => row.installed && row.localTypeId?.id === typeId.id).at(-1)?.conversation_id;
  const { lines } = useAssetExchange(from);
  const line = lines.find((x) => x.asset.typeid === pack);
  if (!from || !line) return null;
  return (
    <div className="-mx-2 -mt-2 [&>div]:px-3" data-missing-icons>
      <AssetExchangeLine conversationId={from} line={line} open={null} />
    </div>
  );
}

/** What the picker shows, and the reason when a choice could not be saved. */
function IconChoices({ typeId }: { typeId: TypeId }) {
  const { t } = useLingui();
  const own = useOwnIcon()({ type: typeId.type, id: typeId.id });
  const [refusal, setRefusal] = useState('');
  const choose = async (icon: string | null, color?: string | null) => {
    setRefusal('');
    try {
      await setOwnIcon(typeId, icon, color);
    } catch (error) {
      setRefusal(errorMessage(error, t`The icon could not be saved`));
    }
  };
  const action = <MakeIconButton typeId={typeId} />;
  const picker = { value: own?.icon ?? null, onChange: (icon: string | null) => void choose(icon), action };
  return (
    <>
      {own?.icon_pack && !isCustomIconName(own.icon) && <MissingIcons typeId={typeId} pack={own.icon_pack} />}
      {iconColorFieldOf(typeId.type) ? (
        <IconColorPicker
          icon={picker.value}
          color={(own?.color || null) as NoteColorToken | null}
          typeIcon={createElement(iconForType(typeId.type), { className: 'h-3.5 w-3.5 shrink-0' })}
          typeTitle={labelForType(typeId.type)}
          action={action}
          // A colour picked before any icon colours the type's own one, as on a tab.
          onChange={(icon, color) => void choose(icon ?? dataManager.iconForType(typeId.type) ?? null, color)}
          onReset={() => void choose(null)}
        />
      ) : typeId.type === WebApp.type ? (
        <IconPicker {...picker} />
      ) : (
        <IconGrid {...picker} gridClassName={WIDE_ICON_GRID} />
      )}
      {refusal && (
        <p role="alert" className="rounded-md border border-red-500/60 bg-red-500/10 px-2 py-1.5 text-xs text-foreground">
          {refusal}
        </p>
      )}
    </>
  );
}

/** A thing's icon as a button that opens the icon picker, with the wand; with the colours too for a type that keeps one.
 *  The choice is written to the thing's own file, or to the thing itself when it has none (a project). */
export function EntityIconPicker({
  typeId,
  disabled,
  className,
  testId,
  children,
}: {
  typeId: TypeId;
  disabled?: boolean;
  className?: string;
  testId?: string;
  /** The icon, as this place draws it. */
  children: ReactNode;
}) {
  const { t } = useLingui();
  return (
    <Popover>
      <PopoverTrigger asChild disabled={disabled}>
        <button
          type="button"
          aria-label={t`Change icon`}
          title={disabled ? undefined : t`Change icon`}
          data-testid={testId}
          onClick={stop}
          onKeyDown={stop}
          className={cn('flex shrink-0 items-center justify-center', className)}
        >
          {children}
        </button>
      </PopoverTrigger>
      {/* A fixed width: the grid's 1fr columns collapse to nothing in a shrink-to-fit popover. An app's icon can be an
          emoji, picked in a narrower one. */}
      <PopoverContent
        align="start"
        onClick={stop}
        onKeyDown={stop}
        className={cn('space-y-2 p-2 has-[[data-missing-icons]]:w-[400px]', typeId.type === WebApp.type ? 'w-72' : 'w-[344px]')}
      >
        <IconChoices typeId={typeId} />
      </PopoverContent>
    </Popover>
  );
}
