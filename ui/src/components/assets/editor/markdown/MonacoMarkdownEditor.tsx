import Editor, { type OnMount } from '@monaco-editor/react';
import { applyShikiTheme, monacoTheme } from '@src/components/code-editor/shikiMonaco';
import { useTheme } from 'next-themes';
import { useCallback, useRef } from 'react';

export function MonacoMarkdownEditor({
  value,
  onChange,
  onUserEdit,
  onCursorLineChange,
  initialLine,
}: {
  value: string;
  onChange: (v: string) => void;
  onUserEdit?: () => void;
  onCursorLineChange?: (bodyLine: number) => void;
  initialLine?: number | null;
}) {
  const { resolvedTheme } = useTheme();
  // Capture initialLine at mount via a ref so handleMount can read the latest
  // value supplied at first render without re-mounting on prop changes.
  const initialLineRef = useRef(initialLine ?? null);
  const onCursorLineChangeRef = useRef(onCursorLineChange);
  onCursorLineChangeRef.current = onCursorLineChange;

  const handleMount = useCallback<OnMount>((editor) => {
    // Mark "user has interacted" only when restoring from a known line OR when
    // the user actually clicks/types. Initial-mount cursor at line 1 with no
    // restoration must not emit (matches Q3: no badge until first interaction).
    let userInteracted = false;
    const target = initialLineRef.current;
    if (target != null && target > 0) {
      editor.setPosition({ lineNumber: target, column: 1 });
      editor.revealLineInCenter(target);
      userInteracted = true;
    }
    const dom = editor.getDomNode();
    if (dom) {
      const onUser = () => {
        userInteracted = true;
      };
      dom.addEventListener('mousedown', onUser);
      dom.addEventListener('keydown', onUser);
    }
    editor.onDidChangeCursorPosition((e) => {
      if (!userInteracted) return;
      onCursorLineChangeRef.current?.(e.position.lineNumber);
    });
  }, []);

  return (
    <Editor
      height="100%"
      language="markdown"
      value={value}
      onChange={(v, event) => {
        onChange(v ?? '');
        if (!event.isFlush) onUserEdit?.();
      }}
      onMount={(editor, monaco) => {
        handleMount(editor, monaco);
        applyShikiTheme(monaco, 'markdown', resolvedTheme);
      }}
      theme={monacoTheme(resolvedTheme)}
      options={{
        minimap: { enabled: false },
        wordWrap: 'on',
        lineNumbers: 'on',
        folding: false,
        fontSize: 13,
        scrollBeyondLastLine: false,
        padding: { top: 12, bottom: 12 },
      }}
    />
  );
}
