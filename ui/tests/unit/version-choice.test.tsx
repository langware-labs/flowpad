import '@testing-library/jest-dom/vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { KeepVersion, Project } from '@sdk';

import { withVersionChoice } from '@src/components/version-choice/version-choice';
import { VersionChoiceHost } from '@src/components/version-choice/VersionChoiceHost';

const PROJECT = '9b439633-3e3a-40ad-b44f-8fe92dae8959';
const refusal = (data: object) =>
  Object.assign(new Error('refused'), { response: { status: 409, data: { message: 'same lines', data } } });
const conflict = refusal({ code: 'asset_conflict', files: ['agent/system_prompt.md'], project_id: PROJECT });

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
});
