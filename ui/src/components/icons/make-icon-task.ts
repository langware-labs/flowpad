import { t } from '@lingui/core/macro';
import type { TypeId } from '@sdk';
import type { VibeTask } from '@src/components/vibe-button/open-vibe-task';
import { DockPointer } from '@src/navigation/DockPointer';

/** The chat that makes an icon for `typeId` or its `tab`: the Icon Builder, with its page beside it. */
export function makeIconTask(typeId?: TypeId, tab = false): VibeTask {
  const target = typeId?.toString() ?? '';
  return {
    title: t`Make an icon`,
    agent: 'icon-builder',
    ask: t`What should the icon show?`,
    about: typeId ? [typeId] : [],
    task: 'Use the icon-maker skill: the page beside this chat knows what the icon is for.',
    beside: DockPointer.forIconBuilder(typeId, tab),
    contextData: { icon_drafts: { target, tab, drafts: [] } },
    // One chat per thing; an icon for nothing in particular is a new chat every time.
    ...(target ? { chatKey: `icon:${target}${tab ? ' --tab' : ''}` } : {}),
  };
}
