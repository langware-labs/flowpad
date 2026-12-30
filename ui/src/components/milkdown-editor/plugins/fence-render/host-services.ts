/**
 * Capabilities the app lends to fence renderers.
 *
 * A renderer runs inside a plain ProseMirror NodeView — no React tree, so no
 * hooks and no context. Anything it needs from the app (navigation, where
 * projects live) has to be handed in. This is that seam, carried on a Milkdown
 * `$ctx` slice the same way `prismConfig` carries its own configuration, and
 * read at render time so the values stay live rather than frozen at mount.
 *
 * Deliberately app-primitives, not renderer concepts: "open a file", "where is
 * this project" — nothing here knows what an interface block is.
 */

import { $ctx } from '@milkdown/utils';

import type { BlockIndex } from '@src/components/tags/block-index';

/** The statements blocks of the document's project, as a block shows its own links. Absent where the app has none (the hub). */
export interface BlockLinks {
  /** `undefined` until they are read. */
  index(): BlockIndex | undefined;
  /** Call `listener` each time they are read anew. Returns the way to stop. */
  watch(listener: () => void): () => void;
  /** Open the block browser on `tag`. */
  open(tag: string): void;
  /** List the blocks at `anchor`, for the block `tag` that already depends on `chosen`; `onPick` gets the one picked. */
  pick(anchor: HTMLElement, tag: string, chosen: string[], onPick: (tag: string) => void): void;
}

export interface FenceHostServices {
  /**
   * Open a file in the appropriate editor, optionally at a line.
   *
   * `path` is an ABSOLUTE MACHINE path. The host converts it to whatever the
   * dock layer addresses files with, so renderers never deal in VFS paths or
   * compute nodes.
   */
  openFile(path: string, options?: { line?: number }): void;
  /**
   * Show a read-only peek at a file, scrolled to and highlighting `line` —
   * the same dialog mechanism message attachments use for their previews.
   * Same absolute-machine-path contract as `openFile`.
   */
  previewFile(path: string, options?: { line?: number }): void;
  /** Root path of the project the current document belongs to, if any. */
  documentProjectRoot(): string | null;
  /** Root path of a project by id, or null when it isn't available locally. */
  projectRootById(projectId: string): string | null;
  /** Open the tag browser on `tag`, where every tagged thing is. Absent where the app has no tags (the hub). */
  openTag?: (tag: string) => void;
  /**
   * Open the quick tag edit of `tag` at `anchor`; `onPick` gets the tag the person picked.
   * Absent where the app has no tags (the hub).
   */
  pickTag?: (anchor: HTMLElement, tag: string, onPick: (tag: string) => void) => void;
  blocks?: BlockLinks;
  /** Send `prompt` to the chat beside the document. Absent where there can be none, or the document is only read. */
  askChat?: (prompt: string) => Promise<void>;
}

/**
 * Inert defaults, so an editor that never configures the slice still renders —
 * blocks simply report that they cannot resolve or navigate.
 */
export const NO_HOST_SERVICES: FenceHostServices = {
  openFile: () => {},
  previewFile: () => {},
  documentProjectRoot: () => null,
  projectRootById: () => null,
};

export const fenceHostServicesCtx = $ctx<FenceHostServices, 'fenceHostServices'>(
  NO_HOST_SERVICES,
  'fenceHostServices',
);
