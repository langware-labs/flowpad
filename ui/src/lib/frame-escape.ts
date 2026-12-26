import { ESCAPE_MESSAGE, onHostMessage } from '@sdk/apps/nano-protocol';

/**
 * A page shown in a frame has the keyboard once it is clicked, so the app never hears Esc. The page
 * passes on an Esc it did not use (`flow_sdk/core/webapp/presence.py`), and it is pressed again here,
 * on that frame: full screen and dialogs close as if the page were part of the app.
 */
export function hearEscapeFromFrames(): void {
  onHostMessage(ESCAPE_MESSAGE, () => {
    const frame = document.activeElement;
    if (frame instanceof HTMLIFrameElement)
      frame.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }));
  });
}
