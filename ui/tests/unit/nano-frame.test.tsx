/** The one frame of a nano-app, locked: what it is handed, what it may say, and what it may load. */
import { act, render, waitFor } from '@testing-library/react';
import { createRef } from 'react';
import { describe, expect, it, vi } from 'vitest';
import { NanoFrame, type NanoFrameHandle } from '@src/components/nano-app/NanoFrame';
import { lockedDocument } from '@src/components/nano-app/locked-document';
import { onHostSkin } from '@src/components/nano-app/skin';
import { runAppIn } from '../support/locked-app';

const APP = `<html><head></head><body><template data-slot="panel"><p>panel</p></template><main data-slot="page">page</main>
<script type="module">import { nano } from '/sdk/flowpad-sdk.js';
const app = await nano.start();
app.emit('opened', { slot: app.slot, input: app.input, saved: app.saved });
app.on('add', (n) => app.emit('sum', n + 1));
app.on('other', () => app.open('page'));
app.on('keep', (what) => app.save(what));
app.on('break', () => { throw new Error('broken'); });
</script></body></html>`;

function mount(html = APP) {
  const said = { onReady: vi.fn(), onOutput: vi.fn(), onOpen: vi.fn(), onSave: vi.fn(), onError: vi.fn(), onMessage: vi.fn() };
  const handle = createRef<NanoFrameHandle>();
  render(
    <NanoFrame
      ref={handle}
      source={{ mode: 'locked', html }}
      slot="panel"
      title="t"
      testId="frame"
      opened={{ input: { kind: 'crm.lead', value: { name: 'Ada' } }, saved: 7 }}
      {...said}
    />,
  );
  return { ...said, send: (name: string, data?: unknown) => handle.current!.send(name, data) };
}

describe('a locked nano-app', () => {
  it('opens on what the host hands it, in the slot asked for, wearing the host look', async () => {
    document.documentElement.style.setProperty('--background', '0 0% 7%');
    const { onOutput } = mount();
    const page = await runAppIn('frame');
    await waitFor(() =>
      expect(onOutput).toHaveBeenCalledWith('opened', { slot: 'panel', input: { kind: 'crm.lead', value: { name: 'Ada' } }, saved: 7 }),
    );
    expect(page.querySelector('[data-slot-mounted="panel"] p')?.textContent).toBe('panel');
    expect(page.querySelector<HTMLElement>('[data-slot="page"]')!.hidden).toBe(true);
    expect(page.documentElement.style.getPropertyValue('--background')).toBe('0 0% 7%');
    act(() => void document.documentElement.style.setProperty('--background', '0 0% 99%'));
    await waitFor(() => expect(page.documentElement.style.getPropertyValue('--background')).toBe('0 0% 99%'));
  });

  it('is told of a new look, and of no other change of the page around it', async () => {
    const told = vi.fn();
    const stop = onHostSkin(told);
    document.documentElement.style.setProperty('--keyboard-inset', '12px');
    await Promise.resolve();
    expect(told).not.toHaveBeenCalled();
    document.documentElement.style.setProperty('--background', '0 0% 42%');
    await waitFor(() => expect(told).toHaveBeenCalledTimes(1));
    stop();
  });

  it('hears events and answers, saves, asks for another slot, and says when its script failed', async () => {
    const { send, onOutput, onOpen, onSave, onError } = mount();
    await runAppIn('frame');
    await waitFor(() => expect(onOutput).toHaveBeenCalled());
    send('add', 4);
    send('keep', { a: 1 });
    send('other');
    await waitFor(() => expect(onOutput).toHaveBeenLastCalledWith('sum', 5));
    await waitFor(() => expect(onOpen).toHaveBeenCalledWith('page'));
    expect(onSave).toHaveBeenCalledWith({ a: 1 });
    expect(onError).not.toHaveBeenCalled();
    send('break');
    await waitFor(() => expect(onError).toHaveBeenCalledWith('broken'));
  });

  it('is not heard from any other window', () => {
    const { onOutput, onReady } = mount();
    for (const type of ['flowpad:nano-output', 'flowpad:nano-ready'])
      act(() => void window.dispatchEvent(new MessageEvent('message', { data: { type, name: 'x' }, source: window })));
    expect(onOutput).not.toHaveBeenCalled();
    expect(onReady).not.toHaveBeenCalled();
  });

  it('is shown with scripts and nothing else', () => {
    mount('<iframe src="https://x.example"></iframe><p title="a &amp; b">hi</p>');
    const frame = document.querySelector<HTMLIFrameElement>('[data-testid="frame"]')!;
    expect(frame.getAttribute('sandbox')).toBe('allow-scripts');
    const outer = new DOMParser().parseFromString(frame.getAttribute('srcdoc')!, 'text/html');
    const policy = outer.querySelector('meta[http-equiv]')!.getAttribute('content')!;
    for (const rule of ["default-src 'none'", "connect-src 'none'", "frame-src 'none'", "form-action 'none'"])
      expect(policy).toContain(rule);
    const app = outer.querySelector('iframe')!;
    expect(app.getAttribute('sandbox')).toBe('allow-scripts');
    const inner = new DOMParser().parseFromString(app.getAttribute('srcdoc')!, 'text/html');
    expect(inner.querySelector('iframe'), 'no frame of its own').toBeNull();
    expect(inner.querySelector('p')?.title).toBe('a & b');
  });

  it('gets its runtime before its first script, whatever is written before it', () => {
    const first = '<script>first()</script>';
    for (const html of [`<!doctype html><html><head lang="en">${first}`, first, `${first}<header>x</header>`, `<!-- <head> -->${first}<head>`]) {
      const inner = new DOMParser().parseFromString(lockedDocument(html), 'text/html').querySelector('iframe')!.getAttribute('srcdoc')!;
      const [runtime, app] = ['flowpadSdk', 'first()'].map((word) => inner.indexOf(word));
      expect(runtime).toBeGreaterThan(-1);
      expect(runtime, html).toBeLessThan(app);
    }
  });
});
