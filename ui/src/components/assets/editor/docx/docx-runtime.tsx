/**
 * Everything heavy the .docx editor needs — the editor library, its stylesheet, its fonts and
 * the comments model. Imported ONLY through `import()` from `DocxFileEditor`, so nothing else
 * downloads it. Font files load one by one, only the families a document uses.
 *
 * Only the Apache-2.0 packages may be used here (`react`, `core`, `fonts`, `i18n`). The
 * library's `pro`, `editor-api`, `docx-to-pdf` and `telemetry` packages forbid distribution.
 */
import { useLingui } from '@lingui/react/macro';
import { cn } from '@src/lib/utils';
import { MessageSquarePlus } from 'lucide-react';
import { useCallback, useEffect, useMemo } from 'react';
import {
  DocxEditor,
  LocaleProvider,
  useChromeTranslate,
  useDocxEditor,
  useEditorState,
  useFonts,
  useHighlights,
  type Editor,
} from '@docx-editor.dev/react';
import { packagedFonts } from '@docx-editor.dev/fonts';
import type { Translations } from '@docx-editor.dev/i18n';
import '@docx-editor.dev/core/styles/editor.css';
import './docx-editor.css';
import type { TextRange } from './docx-comments';

export { applyCommentAction, readReview } from './docx-comments';
export type { Editor };

/** The library's own labels in the interface language; English is built in. */
export async function loadLabels(locale: string): Promise<Translations | undefined> {
  if (locale.startsWith('he')) return (await import('@docx-editor.dev/i18n/he')).default;
  if (locale.startsWith('ar')) return (await import('@docx-editor.dev/i18n/ar')).default;
  return undefined;
}

interface DocxSurfaceProps {
  bytes: Uint8Array;
  readOnly: boolean;
  dark: boolean;
  locale: string;
  labels: Translations | undefined;
  /** What to mark as commented, and which of it is the open thread's. */
  marks: readonly TextRange[];
  activeMarks: readonly TextRange[];
  /** The editor once its document is open; null when it goes away. */
  onEditor: (editor: Editor | null) => void;
  /** The document was changed by a person (not by opening it). */
  onEdit: () => void;
  onOpenFailure: () => void;
  onComment: () => void;
}

function Bridge({ onEditor, onOpenFailure }: Pick<DocxSurfaceProps, 'onEditor' | 'onOpenFailure'>) {
  const editor = useDocxEditor();
  const ready = useEditorState((s) => !s.isLoading && !s.isOpening && !s.openFailure);
  const failed = useEditorState((s) => !!s.openFailure);
  useEffect(() => {
    if (!editor || !ready) return;
    onEditor(editor);
    return () => onEditor(null);
  }, [editor, ready, onEditor]);
  useEffect(() => {
    if (failed) onOpenFailure();
  }, [failed, onOpenFailure]);
  return null;
}

function CommentMarks({ marks, activeMarks }: Pick<DocxSurfaceProps, 'marks' | 'activeMarks'>) {
  useHighlights('comments', marks, { className: 'docx-comment-mark' });
  useHighlights('comment-active', activeMarks, { className: 'docx-comment-mark-active', priority: 1 });
  return null;
}

const useCanComment = () => useEditorState((s) => !!s.selectionRange && !s.selectionCollapsed);

/** The library's toolbar and menus, without what only its paid package can do. */
function Chrome({ onComment }: Pick<DocxSurfaceProps, 'onComment'>) {
  const { t } = useLingui();
  const chromeT = useChromeTranslate();
  const canComment = useCanComment();
  return (
    <div className="docx-chrome">
      <DocxEditor.Menu t={chromeT} reportIssue={false}>
        <DocxEditor.Menu.File hidden />
        <DocxEditor.Menu.Review hidden />
        <DocxEditor.Menu.Help hidden />
      </DocxEditor.Menu>
      <DocxEditor.Toolbar t={chromeT}>
        <DocxEditor.Toolbar.Slot slotId="review.editingMode" hidden />
        <DocxEditor.Toolbar.Slot slotId="review.comments">
          <DocxEditor.Toolbar.Action
            label={t`Comment`}
            icon={<MessageSquarePlus className="h-4 w-4" />}
            disabled={!canComment}
            disabledReason={t`Select text to comment on it`}
            onSelect={onComment}
          />
        </DocxEditor.Toolbar.Slot>
      </DocxEditor.Toolbar>
    </div>
  );
}

function CommentMenu({ onComment }: Pick<DocxSurfaceProps, 'onComment'>) {
  const { t } = useLingui();
  const chromeT = useChromeTranslate();
  const canComment = useCanComment();
  return (
    <DocxEditor.ContextMenu t={chromeT}>
      <DocxEditor.ContextMenu.Slot slotId="review.addComment" hidden />
      {canComment && <DocxEditor.ContextMenu.Item label={t`Comment`} onSelect={onComment} />}
    </DocxEditor.ContextMenu>
  );
}

export function DocxSurface(props: DocxSurfaceProps) {
  const { bytes, readOnly, dark, locale, labels, onEdit } = props;
  const fonts = useFonts(useMemo(() => packagedFonts(), []));
  const onChange = useCallback(
    (change: { source?: string }) => {
      if (change.source !== 'load') onEdit();
    },
    [onEdit],
  );
  return (
    <LocaleProvider i18n={labels}>
      <div className={cn('docx-editor flex h-full w-full flex-col', dark && 'dark')}>
        <DocxEditor.Root
          document={bytes}
          mode={readOnly ? 'view' : 'edit'}
          colorMode={dark ? 'dark' : 'light'}
          locale={locale}
          fonts={fonts}
          onChange={onChange}
        >
          <Bridge onEditor={props.onEditor} onOpenFailure={props.onOpenFailure} />
          <CommentMarks marks={props.marks} activeMarks={props.activeMarks} />
          {!readOnly && <Chrome onComment={props.onComment} />}
          <DocxEditor.Viewport style={{ flex: 1, minHeight: 0 }}>
            <DocxEditor.Content />
            <DocxEditor.HyperLink />
            {!readOnly && <CommentMenu onComment={props.onComment} />}
          </DocxEditor.Viewport>
        </DocxEditor.Root>
      </div>
    </LocaleProvider>
  );
}
