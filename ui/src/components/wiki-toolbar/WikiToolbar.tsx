/**
 * WikiToolbar — wiki-linkage actions, rendered inline at the right end of
 * Milkdown's formatting toolbar (same `FormatButton` style as Bold/Italic/etc).
 * "Add entity link" opens the search modal; "Add tag" the list of tags at the cursor, as typing `#` does.
 */

import { editorViewCtx, type Editor } from '@milkdown/core';
import { dataContext } from '@sdk';
import { iconForType } from '@src/components/graph-view/icons/iconRegistry';
import { FormatButton } from '@src/components/milkdown-editor/MilkdownEditor';
import { openTagList } from '@src/components/milkdown-editor/plugins/tag-mentions';
import { Link2 } from 'lucide-react';
import { useState } from 'react';
import { useLingui } from '@lingui/react/macro';
import { WikiLinkInsertDialog } from './WikiLinkInsertDialog';

interface WikiToolbarProps {
  /** Imperative handle to the underlying Milkdown editor for cursor inserts. */
  editorRef: React.MutableRefObject<Editor | null>;
  /**
   * Source entity for this doc. When provided, an immediate reindex fires
   * after insert so getLinks() reflects the new edge. When null (e.g. system
   * docs that aren't indexed as entities), insert still works — the edge
   * lands later via sync_to_db once the doc is registered.
   */
  sourceTypeId: string | null;
  onUserEdit?: () => void;
}

export function WikiToolbar({ editorRef, sourceTypeId, onUserEdit }: WikiToolbarProps) {
  const { t } = useLingui();
  const [dialogOpen, setDialogOpen] = useState(false);
  const TagIcon = iconForType('tag');

  return (
    <>
      <FormatButton
        title={t`Add entity link`}
        icon={<Link2 className="h-3.5 w-3.5" />}
        testId="wiki-toolbar-add-link"
        onMouseDown={(e) => {
          e.preventDefault();
          setDialogOpen(true);
        }}
      />
      {dataContext.caps.localFiles && (
        <FormatButton
          title={t`Add tag`}
          icon={<TagIcon className="h-3.5 w-3.5" />}
          testId="wiki-toolbar-add-tag"
          onMouseDown={(e) => {
            e.preventDefault();
            editorRef.current?.action((ctx) => openTagList(ctx.get(editorViewCtx)));
          }}
        />
      )}
      <WikiLinkInsertDialog
        open={dialogOpen}
        onOpenChange={setDialogOpen}
        editorRef={editorRef}
        sourceTypeId={sourceTypeId}
        onUserEdit={onUserEdit}
      />
    </>
  );
}
