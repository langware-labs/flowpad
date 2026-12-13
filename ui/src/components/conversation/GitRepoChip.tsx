import { useState } from 'react';
import type { TypeId } from '@sdk';
import { EntityChip } from '@src/components/conversation/EntityChip';
import { labelForType } from '@src/components/graph-view/icons/iconRegistry';

/** What the sender put on the attachment: no desktop holds a row for a hub-hosted repository. */
function carried(preview: string | null | undefined): { name?: string; clone_url?: string } {
  try {
    const value: unknown = JSON.parse(preview ?? '');
    return value && typeof value === 'object' ? (value as { name?: string; clone_url?: string }) : {};
  } catch {
    return {};
  }
}

/**
 * A hub git repository attached to a message. It shows the repository's name and copies a ready
 * `git clone <address>` line: a repository is not a place in the app to open.
 */
export function GitRepoChip({ typeId, preview }: { typeId: TypeId; preview?: string | null }) {
  const [copied, setCopied] = useState(false);
  const { name, clone_url: cloneUrl } = carried(preview);
  const command = cloneUrl ? `git clone ${cloneUrl}` : null;
  const label = name || labelForType(typeId.type);
  return (
    <EntityChip
      entity={{ type: typeId.type, id: String(typeId.id), name: copied ? `✓ ${label}` : label }}
      muted={!command}
      title={command ?? undefined}
      onClick={() => {
        if (!command) return;
        void navigator.clipboard
          .writeText(command)
          .then(() => setCopied(true))
          .catch(() => undefined); // the clipboard may be blocked outside a secure context
      }}
    />
  );
}
