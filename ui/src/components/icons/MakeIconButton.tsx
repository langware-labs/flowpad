import { useLingui } from '@lingui/react/macro';
import type { TypeId } from '@sdk';
import { VibeButton } from '@src/components/vibe-button/VibeButton';

/**
 * The wand beside an icon picker's search: opens a Vibe chat that draws an icon, says where it will save it, asks, and
 * puts it on what the picker was opened for (docs/icons.md, "An icon somebody makes").
 */
export function MakeIconButton({
  typeId,
  tab = false,
  blocked,
  onOpen,
}: {
  /** What the icon is for; absent while it is not saved yet, which `blocked` says. */
  typeId?: TypeId;
  /** For its tab, not for the thing itself. */
  tab?: boolean;
  /** Why it cannot be used right now. */
  blocked?: string;
  /** The chat is about to open: close the picker. */
  onOpen?: () => void;
}) {
  const { t } = useLingui();
  const target = `${typeId?.toString()}${tab ? ' --tab' : ''}`;
  return (
    <VibeButton
      title={t`Make an icon`}
      about={typeId ? [typeId] : []}
      task={`Use the icon-maker skill to make an icon for \`${target}\`.`}
      ask={t`What should the icon show?`}
      chatKey={`icon:${target}`}
      onReady={onOpen}
      blocked={blocked}
      className="size-7"
      testId="make-icon"
    />
  );
}
