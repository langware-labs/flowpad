/**
 * `ViewModeStore` — the one policy deciding which tab events mint `last_mode`.
 * Pure table + plain-object targets: no cache, no router, no mocks beyond `save`.
 */
import {
  shouldStore,
  VIEW_MODE_STORE,
  ViewModeEvent,
  ViewModeMemory,
  ViewModeStore,
} from '@sdk';
import { describe, expect, it, vi } from 'vitest';

const target = (last_mode: string | null = null) => ({ last_mode, save: vi.fn().mockResolvedValue(undefined) });

describe('shouldStore', () => {
  it.each([
    [ViewModeStore.TabCreate, [ViewModeEvent.TabCreate, ViewModeEvent.ModeSwitch]],
    [ViewModeStore.TabOpen, [ViewModeEvent.TabCreate, ViewModeEvent.TabOpen, ViewModeEvent.ModeSwitch]],
    [ViewModeStore.ModeSwitch, [ViewModeEvent.ModeSwitch]],
    [ViewModeStore.Never, []],
  ])('%s stores exactly %j', (policy, stored) => {
    for (const event of Object.values(ViewModeEvent)) {
      expect(shouldStore(policy, event)).toBe(stored.includes(event));
    }
  });

  it('a session tab remembers the mode it was last shown in; a project remembers none', () => {
    // Leaving a tab and coming back must never change its mode, however that
    // mode got on screen — and only a session has one.
    expect(VIEW_MODE_STORE).toEqual({ tab: ViewModeStore.TabOpen, project: ViewModeStore.Never });
  });
});

describe('ViewModeMemory.record', () => {
  it('applies each scope policy independently', () => {
    const memory = new ViewModeMemory({ tab: ViewModeStore.TabOpen, project: ViewModeStore.ModeSwitch });
    const tab = target();
    const project = target();

    memory.record(ViewModeEvent.TabOpen, { tab, project }, 'advanced');

    expect(tab.last_mode).toBe('advanced');
    expect(tab.save).toHaveBeenCalledTimes(1);
    expect(project.save).not.toHaveBeenCalled();
  });

  it('never saves an unchanged mode', () => {
    const tab = target('vibe');
    new ViewModeMemory().record(ViewModeEvent.ModeSwitch, { tab }, 'vibe');
    expect(tab.save).not.toHaveBeenCalled();
  });

  it('shown in another mode and straight back while the first save is out: the newest mode wins', async () => {
    // A save answers with the entity as it was saved: the answer to the OLDER
    // save writes the older mode back over the newer one.
    const answers: Array<() => void> = [];
    const tab = {
      last_mode: 'advanced' as string | null,
      save: vi.fn(function (this: { last_mode: string | null }) {
        const saved = this.last_mode;
        return new Promise<void>((resolve) =>
          answers.push(() => {
            this.last_mode = saved;
            resolve();
          }),
        );
      }),
    };
    const memory = new ViewModeMemory();

    memory.record(ViewModeEvent.TabOpen, { tab }, 'vibe');
    memory.record(ViewModeEvent.TabOpen, { tab }, 'advanced');
    expect(tab.last_mode, 'read before any save answered').toBe('advanced');
    expect(tab.save, 'one save at a time').toHaveBeenCalledTimes(1);

    answers[0]();
    await vi.waitFor(() => expect(tab.save).toHaveBeenCalledTimes(2));
    expect(tab.last_mode, 'after the older save answered').toBe('advanced');
    answers[1]();
    await Promise.resolve();
    await Promise.resolve();
    expect(tab.last_mode).toBe('advanced');
    expect(tab.save).toHaveBeenCalledTimes(2);
  });

  it('Never writes nothing, even on a switch', () => {
    const tab = target();
    new ViewModeMemory({ tab: ViewModeStore.Never, project: ViewModeStore.Never }).record(
      ViewModeEvent.ModeSwitch,
      { tab },
      'dev',
    );
    expect(tab.save).not.toHaveBeenCalled();
  });
});
