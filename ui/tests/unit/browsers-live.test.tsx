/** A change to this computer's browsers shows at once in the footer's menu and in every channel row. Fake timers
 *  stand still here, so the 5-second poll never fires: what shows, shows because the change was heard. */
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { BROWSERS_CHANGED_TAG, type BrowserStatus, type IBrowser } from '@sdk';
import { EventBus } from '@sdk/tags/EventBus';
import { connectionManager } from '@sdk/websocket';

const project = vi.hoisted(() => ({ id: 'p-1', browserStatus: vi.fn() }));
vi.mock('@sdk/react/primary-content', () => ({ useAfterPrimaryContent: () => true }));
vi.mock('@src/hooks/use-project-location', () => ({ useProjectLocation: () => ({ project }) }));
vi.mock('@src/hooks/entity-hooks', () => ({ useEntitiesQuery: () => ({ data: [] }) }));
vi.mock('@src/navigation/useDockNavigation', () => ({ useCurrentDock: () => null, useNavigationActions: () => ({ openDock: vi.fn() }) }));

import { BrowserChip } from '@src/components/footer/BrowserChip';
import { useChannelBrowsers } from '@src/components/data-sources/use-channel-browser';

let names: string[];
const answer = () =>
  ({
    selected: '', control: true, last_use: null,
    session: { browser: '', name: '', kind: '', source: 'none', worker: '', asked: '', reason: 'nothing_selected' },
    browsers: names.map((name) => ({ id: `canary:${name}`, name, app: 'canary', owner: 'flowpad', driver: 'chrome_debug', state: 'ready', needs: '', action: 'open', pickable: true, hidden: false, checks: [] }) as unknown as IBrowser),
  }) as unknown as BrowserStatus;
const told = () => act(async () => void EventBus.emit(BROWSERS_CHANGED_TAG, 'browser:list', {}));

const Channel = () => <p data-testid="channel">{(useChannelBrowsers().status?.browsers ?? []).map((b) => b.name).join()}</p>;

beforeEach(() => {
  vi.useFakeTimers();
  names = ['Debug'];
  project.browserStatus.mockReset().mockImplementation(() => Promise.resolve(answer()));
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

describe('a change to the browsers of this computer', () => {
  it('shows in the open menu, and so does what was missed while the connection was down', async () => {
    await act(async () => void render(<BrowserChip />));
    fireEvent.click(screen.getByTestId('footer-browser-chip'));
    const listed = () => screen.getByTestId('browser-picker').querySelectorAll('[data-needs]');
    const shown = () => [...listed()].map((row) => row.getAttribute('data-testid')!.replace('browser-row-canary:', ''));
    expect(shown()).toEqual(['Debug']);
    names = ['Debug', 'Burner'];
    await told();
    expect(shown()).toEqual(names);
    names = ['Debug', 'Made meanwhile'];
    await act(async () => void connectionManager.emit('on_reconnected'));
    expect(shown()).toEqual(names);
  });

  it('an answer from before the change never replaces the one from after it', async () => {
    let late: (status: BrowserStatus) => void = () => {};
    project.browserStatus.mockImplementationOnce(() => new Promise((done) => (late = done)));
    render(<BrowserChip />);
    const before = answer();
    names = ['Debug', 'Burner'];
    await told();
    await act(async () => late(before));
    fireEvent.click(screen.getByTestId('footer-browser-chip'));
    expect(screen.getByTestId('browser-row-canary:Burner')).toBeTruthy();
  });

  it('reaches every channel row with one request, and none once they are gone', async () => {
    let view!: ReturnType<typeof render>;
    await act(async () => void (view = render(<><Channel /><Channel /><Channel /></>)));
    project.browserStatus.mockClear();
    names = ['Debug', 'Burner'];
    await told();
    expect(screen.getAllByTestId('channel').map((row) => row.textContent)).toEqual(Array(3).fill('Debug,Burner'));
    expect(project.browserStatus).toHaveBeenCalledTimes(1);
    view.unmount();
    await told();
    expect(project.browserStatus).toHaveBeenCalledTimes(1);
  });
});
