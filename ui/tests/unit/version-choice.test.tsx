import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { KeepVersion, Project } from '@sdk';

import { withVersionChoice } from '@src/components/version-choice/version-choice';
import { VersionChoiceHost } from '@src/components/version-choice/VersionChoiceHost';
import { VersionConflictChip } from '@src/components/version-choice/VersionConflictChip';

const row = vi.hoisted(() => ({ project: null as unknown }));
vi.mock('@sdk/react/hooks', async (original) => ({
  ...(await original<object>()),
  useEntity: () => ({ data: row.project }),
}));

const PROJECT = '9b439633-3e3a-40ad-b44f-8fe92dae8959';
const refusal = (data: object) =>
  Object.assign(new Error('refused'), { response: { status: 409, data: { message: 'same lines', data } } });
const conflict = refusal({ code: 'asset_conflict', files: ['agent/system_prompt.md'], project_id: PROJECT });

afterEach(cleanup);

describe('withVersionChoice', () => {
  it('publishes again with the version the person chose', async () => {
    const keep = vi.spyOn(Project.prototype, 'keepVersion').mockResolvedValue();
    const publish = vi.fn().mockRejectedValueOnce(conflict).mockResolvedValue('updated');
    render(<VersionChoiceHost />);

    const published = withVersionChoice(publish);
    expect(await screen.findByText('agent/system_prompt.md')).toBeInTheDocument();
    fireEvent.click(screen.getByTestId('version-choice-theirs'));

    await expect(published).resolves.toBe('updated');
    expect(keep).toHaveBeenCalledExactlyOnceWith(KeepVersion.Theirs);
    expect(screen.queryByTestId('version-choice')).toBeNull();
  });

  it('choosing neither, or any other refusal, fails with the refusal', async () => {
    render(<VersionChoiceHost />);
    const cancelled = withVersionChoice(() => Promise.reject(conflict));
    fireEvent.click(await screen.findByText('Cancel'));
    await expect(cancelled).rejects.toBe(conflict);

    const other = refusal({ code: 'not_committed' });
    await expect(withVersionChoice(() => Promise.reject(other))).rejects.toBe(other);
    expect(screen.queryByTestId('version-choice')).toBeNull();
  });

  it('a second conflict waits its turn: both are asked, and both are answered', async () => {
    vi.spyOn(Project.prototype, 'keepVersion').mockResolvedValue();
    const other = refusal({ code: 'asset_conflict', files: ['skill/SKILL.md'], project_id: PROJECT });
    render(<VersionChoiceHost />);
    const first = withVersionChoice(vi.fn().mockRejectedValueOnce(conflict).mockResolvedValue('first'));
    const second = withVersionChoice(() => Promise.reject(other));

    expect(await screen.findByText('agent/system_prompt.md')).toBeInTheDocument();
    expect(screen.queryByText('skill/SKILL.md')).toBeNull();
    fireEvent.click(screen.getByTestId('version-choice-mine'));
    await expect(first).resolves.toBe('first');

    expect(await screen.findByText('skill/SKILL.md')).toBeInTheDocument();
    fireEvent.click(screen.getByText('Cancel'));
    await expect(second).rejects.toBe(other);
    expect(screen.queryByTestId('version-choice')).toBeNull();
  });
});

describe('VersionConflictChip', () => {
  const chip = () =>
    render(
      <>
        <VersionConflictChip projectId={PROJECT} commits>
          1 change not published
        </VersionConflictChip>
        <VersionChoiceHost />
      </>,
    );

  it('says what waits, and the choice publishes with nothing published before it', async () => {
    const keep = vi.spyOn(Project.prototype, 'keepVersion').mockReset().mockResolvedValue();
    row.project = new Project({ id: PROJECT, version_conflicts: ['agent/system_prompt.md'] });
    chip();
    expect(screen.queryByText('1 change not published')).toBeNull();

    fireEvent.click(screen.getByTestId('version-conflict'));
    expect(await screen.findByText('agent/system_prompt.md')).toBeInTheDocument();
    expect(screen.getByTestId('version-choice-publishes')).toHaveTextContent('committed, pushed and published');
    expect(keep).not.toHaveBeenCalled();
    fireEvent.click(screen.getByTestId('version-choice-mine'));
    await waitFor(() => expect(keep).toHaveBeenCalledExactlyOnceWith(KeepVersion.Mine, { commitChanges: true }));
  });

  it('is not there when nothing waits', () => {
    row.project = new Project({ id: PROJECT });
    chip();
    expect(screen.getByText('1 change not published')).toBeInTheDocument();
    expect(screen.queryByTestId('version-conflict')).toBeNull();
  });
});
