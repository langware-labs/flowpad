import type { TypeId } from '@sdk';
import { VibeButton } from '@src/components/vibe-button/VibeButton';
import { makeIconTask } from './make-icon-task';

/**
 * The wand beside an icon picker's search: opens the Icon Builder and its page, which saves an icon and puts it on what
 * the picker was opened for (docs/icons.md, "An icon somebody makes").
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
  return (
    <VibeButton
      {...makeIconTask(typeId, tab)}
      onReady={onOpen}
      blocked={blocked}
      className="size-7"
      testId="make-icon"
    />
  );
}
