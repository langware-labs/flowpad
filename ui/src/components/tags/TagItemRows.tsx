import { useState } from 'react';
import { useLingui } from '@lingui/react/macro';
import { ActionInfo, dataManager, FlowMessage, TypeId } from '@sdk';
import { useEntityBatchState } from '@src/components/entity-batch/EntityBatchHydrator';
import type { GraphNodePayload } from '@src/components/graph-view/graph/loadDepGraph';
import { iconForType, labelForType } from '@src/components/graph-view/icons/iconRegistry';
import { useDockNavigation } from '@src/navigation/useDockNavigation';
import { itemKey, shownType, statementsAt } from './tag-browser-model';
import { color, openAt, useStatementLine } from './tag-browser-parts';
import { messageLabel } from './tag-chip';

/** The things on a tag, each opened by a click. */
export function ItemRows({
  items,
  tag,
  tint,
  ownTab,
}: {
  items: GraphNodePayload[];
  tag: string;
  /** One color for all of them; absent, the palette's. */
  tint?: string;
  /** Open them in a tab of their own, not in the chat this is shown beside. */
  ownTab?: boolean;
}) {
  const { t } = useLingui();
  const statementLine = useStatementLine();
  const { navigation } = useDockNavigation();
  const [failed, setFailed] = useState('');
  const ids = items.filter((item) => item.type === FlowMessage.type).map((item) => item.id);
  const { data: messages, settled } = useEntityBatchState<FlowMessage>(FlowMessage.type, ids);

  async function open(item: GraphNodePayload) {
    try {
      if (item.type === 'file') {
        const path =
          item.properties?.path ||
          item.properties?.asset_ref ||
          (await dataManager.callAction<void, { abs_path?: string }>(new ActionInfo('', 'file', item.id)))?.abs_path;
        if (typeof path === 'string' && path) return navigation.openFile(path);
      } else {
        const at = statementsAt(item, tag)?.inBlock ? tag : null;
        if (await openAt(navigation, new TypeId(item.type, item.id), at, ownTab)) return;
      }
    } catch {
      // Missing rows can outlive the last successful snapshot.
    }
    setFailed(itemKey(item));
  }

  return items.map((item, i) => {
    const type = shownType(item);
    const Icon = iconForType(type);
    const statements = statementsAt(item, tag);
    const isMessage = item.type === FlowMessage.type;
    const message = isMessage ? messages.find((m) => m.id === item.id) : undefined;
    const [sender, subject] = messageLabel(message);
    const label = subject || statements?.heading || item.label || item.id;
    const date = message?.occurredAt;
    return (
      <button
        className="tb-row tb-item"
        style={{ color: tint ?? color(i, items.length) }}
        key={itemKey(item)}
        disabled={isMessage && !settled}
        onClick={() => void open(item)}
      >
        <Icon />
        <span>
          <b dir="auto">{isMessage && !settled ? t`Loading message…` : label}</b>
          <small dir="auto">
            {failed === itemKey(item)
              ? t`Couldn’t open item. Refresh tags and try again.`
              : sender || (statements ? statementLine(statements.counts) : labelForType(type))}
          </small>
        </span>
        {date && (
          <time dateTime={date}>
            {new Date(date).toLocaleDateString(undefined, { month: 'short', day: 'numeric' })}
          </time>
        )}
      </button>
    );
  });
}
