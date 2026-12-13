import { useDirection } from '@radix-ui/react-direction';

import { directionOfText, type TextDirection } from '@src/lib/text-direction';

/**
 * The `dir` for a text input, from the text typed in it — the rule rendered
 * messages follow (`directionOfText`: majority script, the UI locale breaks ties).
 *
 * `undefined` for an empty or uncontrolled input: it inherits the page, so the
 * placeholder stays on the interface's side.
 */
export function useTextDirection(text: unknown): TextDirection | undefined {
  const localeDir = useDirection();
  return typeof text === 'string' && text.trim() ? directionOfText(text, localeDir) : undefined;
}
