import { describe, expect, it } from 'vitest';
import { render, screen } from '@testing-library/react';
import type { IBrowser } from '@sdk';
import { BrowserRow } from '@src/components/footer/BrowserChip';

const noop = () => {};
const browser = {
  id: 'chrome:Default', app: 'chrome', profile: 'Default', owner: 'user', name: 'Private Gmail', icon: 'chrome',
  hidden: false, created: null, last_used: null, driver: 'extension', state: 'failing', needs: '', install_url: '',
  error: 'Codex: Codex did not open the test page in this browser.', action: 'open', pickable: true,
  checks: [
    { worker: 'claude_code', title: 'Claude', ok: true, at: '2026-12-13T10:00:00Z', error: '' },
    { worker: 'codex', title: 'Codex', ok: false, at: '2026-12-13T10:05:00Z', error: 'Codex did not open the test page in this browser.' },
  ],
} as IBrowser;

describe('a browser row', () => {
  it('says which worker reaches the browser and which does not', () => {
    render(
      <BrowserRow browser={browser} selected={false} inSession={false} onSelect={noop} onRename={async () => {}}
        onHide={noop} onOpen={noop} onSetUp={noop} onReset={noop} />,
    );
    const reaches = screen.getByTestId('browser-row-chrome:Default-check-claude_code');
    const fails = screen.getByTestId('browser-row-chrome:Default-check-codex');
    expect([reaches.dataset.ok, reaches.textContent]).toEqual(['true', 'Claude ✓']);
    expect([fails.dataset.ok, fails.textContent, fails.title]).toEqual(['false', 'Codex ✕', browser.checks![1].error]);
  });
});
