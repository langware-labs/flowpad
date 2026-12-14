/**
 * Text a person typed is not HTML: `<ENV VAR NAME>` is a placeholder, not a tag. Without rehype-raw the
 * sanitizer drops the parsed tag, so the words inside the brackets vanish. This turns each `html` node into
 * its own source text (a block-level one gets its own paragraph) so it shows exactly as typed.
 */
import type { Parent, Root, RootContent } from 'mdast';

const BLOCK_PARENTS = new Set(['root', 'blockquote', 'listItem']);

function visit(node: Parent): void {
  node.children = node.children.map((child: RootContent) => {
    if (child.type === 'html') {
      const text = { type: 'text' as const, value: child.value };
      return BLOCK_PARENTS.has(node.type) ? { type: 'paragraph' as const, children: [text] } : text;
    }
    if ('children' in child) visit(child as Parent);
    return child;
  }) as Parent['children'];
}

export default function remarkHtmlAsText() {
  return (tree: Root) => visit(tree);
}
