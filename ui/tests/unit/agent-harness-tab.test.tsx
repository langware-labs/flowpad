/** The Harness tab: a value that is set is a recommendation until it is enforced, and one that is cleared binds nobody. */
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest';
import { HarnessField } from '@sdk';

vi.mock('@src/components/status/use-status-record', () => ({
  useStatusRecord: () => ({ status: { harnesses: [{ worker_type: 'codex', key_providers: ['openai'] }] } }),
}));

import { AgentHarnessTab } from '@src/components/assets/editor/agent-profile/AgentHarnessTab';
import { TooltipProvider } from '@src/components/ui/tooltip';

type Profile = Parameters<typeof AgentHarnessTab>[0]['profile'];
const show = (profile: Profile) => {
  const save = vi.fn(() => Promise.resolve(true));
  render(<AgentHarnessTab profile={profile} save={save} readOnly={false} />, { wrapper: TooltipProvider });
  return save;
};
const pick = async (field: HarnessField, name: RegExp) => {
  await userEvent.click(screen.getByTestId(`agent-harness-${field}-select`));
  await userEvent.click(await screen.findByRole('option', { name }));
};

describe('AgentHarnessTab', () => {
  // jsdom lacks the pointer APIs Radix Select reads when it opens.
  beforeAll(() => {
    Element.prototype.scrollIntoView = vi.fn();
    Element.prototype.hasPointerCapture = vi.fn(() => false);
    Element.prototype.releasePointerCapture = vi.fn();
  });
  afterEach(cleanup);

  it('a picked size is only recommended; enforcing it is a second choice, and Default drops both', async () => {
    const picked = show({});
    expect(screen.queryByTestId('agent-harness-model-binding')).toBeNull();
    await pick(HarnessField.Model, /Balanced/);
    expect(picked).toHaveBeenCalledWith({ model: 'md', enforced: undefined });
    cleanup();
    const bound = show({ model: 'md' });
    fireEvent.click(screen.getByText('Enforced'));
    expect(bound).toHaveBeenCalledWith({ enforced: [HarnessField.Model] });
    cleanup();
    const cleared = show({ model: 'md', enforced: [HarnessField.Model] });
    await pick(HarnessField.Model, /Default/);
    expect(cleared).toHaveBeenCalledWith({ model: undefined, enforced: undefined });
  });

  it('a provider the picked worker cannot call goes back to Default with the pick', async () => {
    const save = show({ provider: 'anthropic', enforced: [HarnessField.Provider] });
    await pick(HarnessField.Worker, /Codex/);
    expect(save).toHaveBeenCalledWith({ worker_type: 'codex', provider: undefined, enforced: undefined });
  });

  it('a model named by hand in agent.json is listed as itself', () => {
    show({ model: 'someone/their-model-9' });
    expect(screen.getByTestId('agent-harness-model-select')).toHaveTextContent('someone/their-model-9');
  });
});
