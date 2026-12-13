/**
 * An ADOPT slot — a pane that shows ONE pooled panel and is not a terminal body
 * (a workspace's session pane). It takes that panel's container and never the
 * stack: were the stack to follow it, every other pooled terminal and chat would
 * be laid out at the pane's width, and move with the pane from layout to layout.
 *
 * The real `terminalPool`, driven through the calls a slot makes; the DOM is the
 * observation point. The rules a panel is active and focused by are pure.
 */
import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import { isPanelActive, panelTakesFocus, terminalPool } from '@src/components/terminal/terminal-pool';

let parking: HTMLDivElement;
let body: HTMLDivElement;
let pane: HTMLDivElement;
const bodySlot = Symbol('terminal-body');
const paneSlot = Symbol('workspace-pane');
const stack = () => terminalPool.stack();
const at = (key: string) => terminalPool.container(key).parentElement;

beforeEach(() => {
  parking = document.body.appendChild(document.createElement('div'));
  body = document.body.appendChild(document.createElement('div'));
  pane = document.body.appendChild(document.createElement('div'));
  terminalPool.setParking(parking);
});

afterEach(() => {
  terminalPool.resetForTests();
  document.body.replaceChildren();
});

describe('an adopt slot', () => {
  it('takes its own panel and leaves the stack parked, with every other panel in it', () => {
    terminalPool.show(bodySlot, 'other', body);
    terminalPool.hide(bodySlot);
    terminalPool.adopt(paneSlot, 'session', pane);

    expect(at('session')).toBe(pane);
    expect(at('other')).toBe(stack());
    expect(pane.contains(stack())).toBe(false);
    expect(terminalPool.getSnapshot()).toMatchObject({ shown: new Set(['session']), adopted: new Set(['session']) });
  });

  it('does not take the stack from the terminal body beside it, whichever showed last', () => {
    terminalPool.show(bodySlot, 'shell', body);
    terminalPool.adopt(paneSlot, 'session', pane);
    expect(stack().parentElement).toBe(body);

    terminalPool.show(bodySlot, 'shell-two', body);
    expect(stack().parentElement).toBe(body);
    expect(at('session')).toBe(pane);
    expect(terminalPool.getSnapshot().adopted).toEqual(new Set(['session']));
  });

  it('gives the panel back to the stack when it lets go', async () => {
    terminalPool.adopt(paneSlot, 'session', pane);
    terminalPool.hide(paneSlot);
    await Promise.resolve();

    expect(at('session')).toBe(stack());
    expect(terminalPool.getSnapshot().adopted.size).toBe(0);
  });

  it('puts the panel’s scroll offsets back each time the panel moves', async () => {
    terminalPool.adopt(paneSlot, 'session', pane);
    const scroller = terminalPool.container('session').appendChild(document.createElement('div'));
    scroller.scrollTop = 140;
    scroller.dispatchEvent(new Event('scroll'));

    // The browser resets a moved node's offsets: into another pane, then back to the stack.
    for (const move of [() => terminalPool.adopt(paneSlot, 'session', body), () => terminalPool.hide(paneSlot)]) {
      scroller.scrollTop = 0;
      move();
      await Promise.resolve();
      expect(scroller.scrollTop).toBe(140);
    }
  });
});

describe('which pooled panel is active, and which takes the focus', () => {
  const shown = new Set(['tab', 'host', 'shell-child']);

  it('the panel the URL names, and the session of the workspace on screen', () => {
    expect(isPanelActive('tab', shown, 'tab', '')).toBe(true);
    expect(isPanelActive('host', shown, 'document', 'host')).toBe(true);
    expect(isPanelActive('host', shown, 'shell-child', 'host')).toBe(true);
    expect(isPanelActive('shell-child', shown, 'shell-child', 'host')).toBe(true);
  });

  it('never a panel no slot shows, nor the tab being left', () => {
    expect(isPanelActive('host', new Set(), 'document', 'host')).toBe(false);
    // The slot of the tab just left still shows it for a commit; the address has moved on.
    expect(isPanelActive('tab', shown, 'other-tab', '')).toBe(false);
    expect(isPanelActive('tab', shown, 'document', 'host')).toBe(false);
  });

  it('focus goes to the panel the URL names; a hosted panel has it on a document tab', () => {
    expect(panelTakesFocus('shell-child', 'shell-child', true)).toBe(true);
    expect(panelTakesFocus('host', 'shell-child', true)).toBe(false);
    expect(panelTakesFocus('host', 'host', true)).toBe(true);
    expect(panelTakesFocus('host', 'document', false)).toBe(true);
  });
});
