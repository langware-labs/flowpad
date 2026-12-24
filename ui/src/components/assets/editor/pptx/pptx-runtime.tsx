/**
 * Everything heavy the .pptx editor needs — the editor library, its stylesheet, its fonts and
 * the comments. Imported ONLY through `import()` from `PptxFileEditor`, so nothing else
 * downloads it. Font files load one by one, only the families a deck uses.
 *
 * Only the Apache-2.0 packages may be used here (`react`, `core`, `i18n`). The library's `pro`,
 * `editor-api` and `pptx-to-pdf` packages forbid distribution.
 */
import { useLingui } from '@lingui/react/macro';
import { MessageSquarePlus } from 'lucide-react';
import { memo, useEffect, useMemo, useRef, useState, type RefObject } from 'react';
import {
  PptxEditor,
  rejectionMessage,
  translatorFor,
  useEditorState,
  useFonts,
  usePptxEditor,
  type PptxEditorInstance,
} from '@pptx-editor.dev/react';
import { packagedFonts } from '@docx-editor.dev/fonts';
import type { EditorRejection } from '@pptx-editor.dev/core/editor';
import '@pptx-editor.dev/core/styles/editor.css';
import './pptx-editor.css';
import type { OfficeEditor } from '../office/use-office-document';
import { hasNotesMaster } from './pptx-comments';

export {
  addComment,
  deleteComment,
  readReview,
  replyToComment,
  resolveComment,
  showThread,
  startDraft,
} from './pptx-comments';

/** The open deck: the library's editor, with the speaker notes being typed counted in. */
export interface PptxDocument extends OfficeEditor {
  editor: PptxEditorInstance;
}

/** Why the library refused a command, in its own words (English only). */
export const refusalMessage = (refusal: EditorRejection) => rejectionMessage(translatorFor(), refusal);

interface PptxSurfaceProps {
  bytes: Uint8Array;
  readOnly: boolean;
  dark: boolean;
  /** The deck once it is open; null when it goes away. */
  onEditor: (document: PptxDocument | null) => void;
  /** The deck was changed by a person (not by opening it). */
  onEdit: () => void;
  onOpenFailure: () => void;
  onComment: () => void;
}

/** Ours, to know the speaker notes among the library's fields. */
const NOTES = 'deck-notes';

function Bridge({
  root,
  onEditor,
  onEdit,
  onOpenFailure,
}: Pick<PptxSurfaceProps, 'onEditor' | 'onEdit' | 'onOpenFailure'> & { root: RefObject<HTMLDivElement> }) {
  const { t } = useLingui();
  const editor = usePptxEditor();
  const opened = useEditorState((s) =>
    s.status === 'ready' && !s.openFailure ? editor?.getDocumentHandle().loadId : undefined,
  );
  const failed = useEditorState((s) => !!s.openFailure);

  useEffect(() => {
    const page = root.current;
    if (!editor || !opened || !page) return;
    let seen = editor.getDocumentHandle().revision;
    // The library reports every change of state, opening and selecting too: only a new revision is an edit.
    const unsubscribe = editor.subscribe(() => {
      const { loadId, revision } = editor.getDocumentHandle();
      if (loadId !== opened || revision === seen) return;
      seen = revision;
      onEdit();
    });
    // Typed notes move the revision only once they are written: until then their keystrokes count.
    let typed = 0;
    const onInput = (e: Event) => {
      if (!(e.target as Element).closest(`.${NOTES}`)) return;
      typed += 1;
      onEdit();
    };
    page.addEventListener('input', onInput);
    onEditor({
      editor,
      save: () =>
        new Promise((resolve) => {
          // The library writes typed notes into the deck when the pointer goes down outside them.
          // Pretend it did: the caret stays where it is, which taking the focus away would not do.
          page.dispatchEvent(new Event('pointerdown'));
          const bytes = editor.save();
          if (!bytes) throw new Error(t`A slide in this file is damaged, so it cannot be saved here.`);
          resolve(bytes);
        }),
      getDocumentHandle: () => {
        const { loadId, revision } = editor.getDocumentHandle();
        return { loadId, revision: revision + typed };
      },
    });
    return () => {
      unsubscribe();
      page.removeEventListener('input', onInput);
      onEditor(null);
    };
  }, [root, editor, opened, onEditor, onEdit, t]);

  useEffect(() => {
    if (failed) onOpenFailure();
  }, [failed, onOpenFailure]);
  return null;
}

export const PptxSurface = memo(function PptxSurface(props: PptxSurfaceProps) {
  const { t } = useLingui();
  const { bytes, readOnly, dark, onComment } = props;
  const root = useRef<HTMLDivElement>(null);
  const fonts = useFonts(useMemo(() => packagedFonts(), []));
  // The library writes notes only into a deck that has a notes master (PowerPoint adds it with the
  // first note), and drops what was typed otherwise: such a deck has no notes to show either.
  const [canHaveNotes, setCanHaveNotes] = useState(false);
  // Kept as it is while open: the library mounts a new menu for every new value.
  const contextMenu = useMemo(
    () => ({
      children: [
        <PptxEditor.ContextMenu.ChartEditData key="chart" hidden />,
        <PptxEditor.ContextMenu.Item key="comment" label={t`Comment`} onSelect={onComment} />,
      ],
    }),
    [onComment, t],
  );
  return (
    <div ref={root} className="h-full w-full">
      <PptxEditor
        document={bytes}
        mode={readOnly ? 'view' : 'edit'}
        colorMode={dark ? 'dark' : 'light'}
        fonts={fonts}
        openFailure={false}
        menu={
          !readOnly && {
            children: (
              <PptxEditor.Menu.Insert>
                <PptxEditor.Menu.ChartInsert hidden />
              </PptxEditor.Menu.Insert>
            ),
          }
        }
        toolbar={
          !readOnly && {
            children: [
              <PptxEditor.Toolbar.ChartInsert key="insert" hidden />,
              <PptxEditor.Toolbar.Group key="chart" id="chart" hidden />,
              <PptxEditor.Toolbar.Action
                key="comment"
                label={t`Comment`}
                icon={<MessageSquarePlus className="h-4 w-4" />}
                onSelect={onComment}
              />,
            ],
          }
        }
        contextMenu={!readOnly && contextMenu}
        notesPane={canHaveNotes && { className: NOTES }}
        onChange={(editor) => setCanHaveNotes(hasNotesMaster(editor))}
        className="h-full w-full"
      >
        <Bridge root={root} onEditor={props.onEditor} onEdit={props.onEdit} onOpenFailure={props.onOpenFailure} />
      </PptxEditor>
    </div>
  );
});
