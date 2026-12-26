import { useMemo, useState, type ReactNode } from 'react';
import { useLingui } from '@lingui/react/macro';
import {
  dataContext,
  FILE_TYPE,
  MessageAttachment,
  QueryRequest,
  setOwnIcon,
  WebApp,
  type AnyEntity,
  type TypeId,
} from '@sdk';
import { AssetExchangeLine } from '@src/components/asset-exchange/AssetExchangeLine';
import { useAssetExchange } from '@src/components/asset-exchange/use-asset-exchange';
import { useAssetReadOnly } from '@src/components/assets/editor/read-only';
import { IconGrid, IconPicker, WIDE_ICON_GRID } from '@src/components/ui/icon-picker';
import { Popover, PopoverContent, PopoverTrigger } from '@src/components/ui/popover';
import { useEntitiesQuery, useEntity } from '@src/hooks/entity-hooks';
import { iconFieldOf, useOwnIcon } from '@src/hooks/use-shown-types';
import { errorMessage } from '@src/lib/error-message';
import { isCustomIconName } from '@src/lib/lucide-by-name';
import { cn } from '@src/lib/utils';
import { MakeIconButton } from './MakeIconButton';

/** Assets nobody edits: the ones that come with Flowpad or with a plugin. */
const SHIPPED = ['system', 'plugin'];

/** Whether this thing can be given an icon here: its type keeps one, and its file is ours to write. */
export function useCanSetIcon(typeId: TypeId | null | undefined): boolean {
  const readOnly = useAssetReadOnly();
  const possible = !!typeId && dataContext.caps.localFiles && !readOnly && !!iconFieldOf(typeId.type);
  const isPage = typeId?.type === FILE_TYPE; // a nano-app is a file: nothing else is known about it
  const { data: entity } = useEntity<AnyEntity>(possible && !isPage ? typeId : null);
  if (!possible) return false;
  if (isPage) return true;
  const at = entity as { scope?: string | null; asset_ref?: string | null; remote?: boolean } | null;
  // One that is only on the hub has no file here to say it.
  return !!at && !SHIPPED.includes(at.scope ?? '') && (!!at.asset_ref || !at.remote);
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

/** A thing's icon as a button that opens the icon picker, with the wand. The choice is written to the thing's own file. */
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
  const own = useOwnIcon()({ id: typeId.id });
  const [refusal, setRefusal] = useState('');
  const choose = async (icon: string | null) => {
    setRefusal('');
    try {
      await setOwnIcon(typeId, icon);
    } catch (error) {
      setRefusal(errorMessage(error, t`The icon could not be saved`));
    }
  };
  const picker = {
    value: own?.icon ?? null,
    onChange: (icon: string | null) => void choose(icon),
    action: <MakeIconButton typeId={typeId} />,
  };
  const emojiToo = typeId.type === WebApp.type; // an app's icon can be an emoji
  return (
    <Popover onOpenChange={() => setRefusal('')}>
      <PopoverTrigger asChild disabled={disabled}>
        <button
          type="button"
          aria-label={t`Change icon`}
          title={disabled ? undefined : t`Change icon`}
          data-testid={testId}
          className={cn('flex shrink-0 items-center justify-center', className)}
        >
          {children}
        </button>
      </PopoverTrigger>
      {/* A fixed width: the grid's 1fr columns collapse to nothing in a shrink-to-fit popover. */}
      <PopoverContent align="start" className={cn('space-y-2 p-2 has-[[data-missing-icons]]:w-[400px]', emojiToo ? 'w-72' : 'w-[344px]')}>
        {own?.icon_pack && !isCustomIconName(own.icon) && <MissingIcons typeId={typeId} pack={own.icon_pack} />}
        {emojiToo ? <IconPicker {...picker} /> : <IconGrid {...picker} gridClassName={WIDE_ICON_GRID} />}
        {refusal && (
          <p role="alert" className="rounded-md border border-red-500/60 bg-red-500/10 px-2 py-1.5 text-xs text-foreground">
            {refusal}
          </p>
        )}
      </PopoverContent>
    </Popover>
  );
}
