/**
 * The top bar outlives the page it addresses. A Share dialog left open on one page must close
 * when the person moves to another: its backdrop covers the whole window, so the new page
 * could not be clicked.
 */
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';

vi.mock('@src/hooks/entity-hooks', () => ({ useEntity: () => ({ data: undefined }) }));
vi.mock('@src/hooks/use-entity-share', () => ({ useEntityShare: () => ({ canShare: true, isAgenticProcess: false }) }));
vi.mock('@src/hooks/share-sources', () => ({
  agenticProcessShareSource: vi.fn(),
  genericEntityShareSource: vi.fn(),
  projectShareSource: vi.fn(),
}));
vi.mock('@src/components/entity-actions/CloudAssetPublishButton', () => ({ CloudAssetPublishButton: () => null }));
vi.mock('@src/components/share-to-conversation/ShareToConversationDialog', () => ({
  ShareToConversationDialog: ({ open }: { open: boolean }) => (open ? <div data-testid="share-dialog" /> : null),
}));
vi.mock('@src/components/project-home/PublishProjectDialog', () => ({ PublishProjectDialog: () => null }));
vi.mock('@src/components/top-nav-bar/BookmarksStarButton', () => ({ BookmarksStarButton: () => null }));
vi.mock('@src/components/top-nav-bar/RecordScreenButton', () => ({ RecordingIndicator: () => null }));
vi.mock('@src/components/top-nav-bar/TopBarMoreMenu', () => ({ TopBarMoreMenu: () => null }));

import { TypeId } from '@sdk';
import { TopBarActions } from '@src/components/top-nav-bar/TopBarActions';
import { TooltipProvider } from '@src/components/ui/tooltip';

const CHART = new TypeId('chart', '11111111-1111-4111-8111-111111111111');
const CONVERSATION = new TypeId('conversation', '22222222-2222-4222-8222-222222222222');

const bar = (target: TypeId) => (
  <TooltipProvider>
    <TopBarActions targetTypeId={target} targetTitle="Page" dock={null} />
  </TooltipProvider>
);

afterEach(cleanup);

it('closes an open Share dialog when the bar moves to another page', () => {
  const { rerender } = render(bar(CHART));
  fireEvent.click(screen.getByTestId('entity-actions-share'));
  expect(screen.queryByTestId('share-dialog')).not.toBeNull();

  rerender(bar(CONVERSATION));

  expect(screen.queryByTestId('share-dialog')).toBeNull();
});
