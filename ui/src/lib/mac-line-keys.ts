/**
 * On a Mac, Home and End in a text box scroll instead of moving the cursor, and a box with nothing
 * to scroll passes the scroll on to the page behind it. Here they go to the start and the end of
 * the line, as on every other system; with Shift they select up to there.
 *
 * It listens before the page does, because forms stop their keys from going further (the tag
 * form). The terminal and the code editor type through a hidden text box and keep their own keys.
 */
export function installMacLineKeys(): void {
  if (!/Mac/i.test(navigator.userAgent)) return;
  window.addEventListener(
    'keydown',
    (e) => {
      if ((e.key !== 'Home' && e.key !== 'End') || e.metaKey || e.ctrlKey || e.altKey) return;
      const el = e.target;
      const textBox =
        el instanceof HTMLTextAreaElement || (el instanceof HTMLInputElement && typeof el.selectionStart === 'number');
      if (!textBox || el.closest('.xterm, .monaco-editor')) return;
      e.preventDefault();
      window
        .getSelection()
        ?.modify(e.shiftKey ? 'extend' : 'move', e.key === 'Home' ? 'backward' : 'forward', 'lineboundary');
    },
    true,
  );
}
