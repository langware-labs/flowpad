/**
 * A hub git repo attached to a message: the chip shows the repo's NAME (carried on the attachment,
 * since no desktop holds a row for it — it used to show the raw `git_repo-<id>`), and a click
 * copies the ready `git clone <address>` line.
 */
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { TypeId } from '@sdk';

vi.mock('@src/navigation/useDockNavigation', () => ({
  useDockNavigation: () => ({ navigation: { openDock: vi.fn() }, currentDock: null, currentTab: null }),
}));

import { GitRepoChip } from '@src/components/conversation/GitRepoChip';

const REPO = new TypeId('git_repo', '11111111-aaaa-4bbb-9ccc-000000000099');
const CLONE = `https://hub.test/api/v1/graph/git_repo/${REPO.id}/git`;

describe('GitRepoChip', () => {
  afterEach(cleanup);

  it('shows the carried name and copies the clone command', () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true });

    render(<GitRepoChip typeId={REPO} preview={JSON.stringify({ name: 'ai-course', clone_url: CLONE })} />);
    const chip = screen.getByTestId(`entity-chip-git_repo-${REPO.id}`);

    expect(chip.textContent).toContain('ai-course');
    expect(chip.textContent).not.toContain(String(REPO.id));
    fireEvent.click(chip);
    expect(writeText).toHaveBeenCalledWith(`git clone ${CLONE}`);
  });
});
