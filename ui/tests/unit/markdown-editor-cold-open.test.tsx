/**
 * Cold-open fast-path invariants for markdown asset editors (Bucket #36):
 *  1. `NavigatorSlot` defers mounting the lazy `AssetsNavigatorSwitch` on
 *     `ASSETS` and `PROJECT` editor routes until `useAfterPrimaryContent()`
 *     latches true, while keeping browse routes immediate.
 *  2. `MarkdownEditor` in default `view` mode renders `[data-testid="editor-mode-chip-view"]`
 *     without importing non-default lazy surfaces (`MonacoMarkdownEditor`,
 *     `ReviewSurface`, `WikiToolbar`, `RevisionsPanel`, `ShareToConversationDialog`,
 *     `LinkSuggestDialog`).
 */
import { cleanup, render, screen, waitFor } from '@testing-library/react';
import { FSRef, PageId, TypeId, type AssetDocument } from '@sdk';
import { AssetEditor } from '@src/navigation/asset-doc-types';
import { ViewType } from '@src/types/ViewType';
import { MemoryRouter } from 'react-router';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const mocks = vi.hoisted(() => ({
  afterPrimary: false,
  currentDock: {
    viewType: 'project' as ViewType,
    page: 'desk' as PageId,
    pointer: 'proj-1/editor/markdown/typeid/markdown-123',
    assetEditor: 'markdown' as AssetEditor | null,
    options: {} as Record<string, string>,
  },
  assetsNavigatorMounts: 0,
  monacoImports: 0,
  reviewImports: 0,
  wikiToolbarImports: 0,
  revisionsImports: 0,
  shareDialogImports: 0,
  linkSuggestImports: 0,
}));

vi.mock('@sdk/react/primary-content', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@sdk/react/primary-content')>();
  return {
    ...actual,
    useAfterPrimaryContent: () => mocks.afterPrimary,
  };
});

vi.mock('@src/navigation/useDockNavigation', () => ({
  useDockNavigation: () => ({
    currentDock: mocks.currentDock,
    isDockUrl: true,
    navigation: { openDock: vi.fn() },
  }),
  useCurrentDock: () => mocks.currentDock,
}));

vi.mock('@src/navigation/navigatorRegistry', () => ({
  NAVIGATOR_REGISTRY: {
    assets: () => {
      mocks.assetsNavigatorMounts += 1;
      return <div data-testid="mock-navigator" />;
    },
    project: () => {
      mocks.assetsNavigatorMounts += 1;
      return <div data-testid="mock-navigator" />;
    },
  },
}));

vi.mock('@src/components/assets/editor/markdown/MonacoMarkdownEditor', () => {
  mocks.monacoImports += 1;
  return { MonacoMarkdownEditor: () => null };
});
vi.mock('@src/components/assets/editor/markdown/ReviewSurface', () => {
  mocks.reviewImports += 1;
  return { ReviewSurface: () => null };
});
vi.mock('@src/components/wiki-toolbar', () => {
  mocks.wikiToolbarImports += 1;
  return { WikiToolbar: () => null };
});
vi.mock('@src/components/assets/editor/revisions/RevisionsPanel', () => {
  mocks.revisionsImports += 1;
  return { RevisionsPanel: () => null };
});
vi.mock('@src/components/share-to-conversation/ShareToConversationDialog', () => {
  mocks.shareDialogImports += 1;
  return { ShareToConversationDialog: () => null };
});
vi.mock('@src/components/assets/editor/markdown/LinkSuggestDialog', () => {
  mocks.linkSuggestImports += 1;
  return { LinkSuggestDialog: () => null };
});

import { NavigatorSlot } from '@src/navigation/NavigatorSlot';
import { MarkdownEditor } from '@src/components/assets/editor/markdown/MarkdownEditor';

class InstantDocFSRef extends FSRef {
  override async readDocument(): Promise<AssetDocument> {
    return {
      body_ref: this.toJSON(),
      raw_text: '# Wiki Doc\n\nBody text.\n',
      body: '# Wiki Doc\n\nBody text.\n',
      fields: {},
      body_start_line: 1,
      revision: 'r1',
    };
  }
}

describe('markdown editor cold-open fast path', () => {
  beforeEach(() => {
    mocks.afterPrimary = false;
    mocks.assetsNavigatorMounts = 0;
    mocks.monacoImports = 0;
    mocks.reviewImports = 0;
    mocks.wikiToolbarImports = 0;
    mocks.revisionsImports = 0;
    mocks.shareDialogImports = 0;
    mocks.linkSuggestImports = 0;
    mocks.currentDock = {
      viewType: ViewType.PROJECT,
      page: PageId.DESK,
      pointer: 'proj-1/editor/markdown/typeid/markdown-123',
      assetEditor: AssetEditor.MARKDOWN,
      options: {},
    };
  });

  afterEach(() => {
    cleanup();
  });

  it('NavigatorSlot defers mounting the assets navigator on editor routes until primary content paints', () => {
    const { rerender } = render(<NavigatorSlot />);
    expect(screen.queryByTestId('mock-navigator')).toBeNull();
    expect(mocks.assetsNavigatorMounts).toBe(0);

    mocks.afterPrimary = true;
    rerender(<NavigatorSlot />);
    expect(screen.getByTestId('mock-navigator')).toBeTruthy();
    expect(mocks.assetsNavigatorMounts).toBe(1);
  });

  it('NavigatorSlot mounts immediately on non-editor browse routes', () => {
    mocks.currentDock = {
      viewType: ViewType.ASSETS,
      page: PageId.DESK,
      pointer: 'list/markdown',
      assetEditor: null,
      options: {},
    };
    render(<NavigatorSlot />);
    expect(screen.getByTestId('mock-navigator')).toBeTruthy();
    expect(mocks.assetsNavigatorMounts).toBe(1);
  });

  it('MarkdownEditor renders view-mode chip without eagerly importing Monaco, Review, WikiToolbar, or dialogs', async () => {
    const fsRef = new InstantDocFSRef(
      '/doc.md',
      new TypeId('markdown', 'd5ee7e25-76c5-4f21-9b22-94cc5f3d65fc'),
      'file',
      false,
    );
    render(
      <MemoryRouter initialEntries={['/dock/project/proj-1/editor/markdown/typeid/markdown-123']}>
        <MarkdownEditor fsRef={fsRef} chatTarget={null} />
      </MemoryRouter>,
    );

    await waitFor(() => {
      expect(screen.getByTestId('editor-mode-chip-view')).toBeTruthy();
    });
    expect(mocks.monacoImports).toBe(0);
    expect(mocks.reviewImports).toBe(0);
    expect(mocks.wikiToolbarImports).toBe(0);
    expect(mocks.revisionsImports).toBe(0);
    expect(mocks.shareDialogImports).toBe(0);
    expect(mocks.linkSuggestImports).toBe(0);
  });
});
