// ```card fences: a typed block drawn as its kind's form (flow_sdk/cards).
import { describe, expect, it, vi } from 'vitest';
import apiClient from '@sdk/client';
import { renderCardBlock } from '@src/components/milkdown-editor/plugins/fence-render/renderers/card';
import { applyCardEdit } from '@src/components/milkdown-editor/plugins/fence-render/renderers/card-edit';

vi.mock('@sdk/client', () => ({ default: { post: vi.fn() } }));

const SOURCE = `id: tapo
kind: brand
status: route  # through SmartThings
route: ../providers/st.md
aliases:
  - TP-Link Tapo`;

const FORM = {
  kind: '--rig--.brand',
  problems: [] as string[],
  form: {
    kind: '--rig--.brand',
    subkind: 'record',
    fields: {
      status: { shape: 'enum:supported|route|soon', description: 'Can we read it.', required: true },
      route: { shape: '?string', description: '', required: false },
      aliases: { shape: '?[string]', description: '', required: false }, // optional list: arrives as text
      cloud: { shape: '?bool', description: '', required: false },
    },
  },
};

async function render(source: string, options: { editable?: boolean; problems?: string[] } = {}) {
  vi.mocked(apiClient.post).mockResolvedValue({ ...FORM, problems: options.problems ?? [] });
  const commits: string[] = [];
  const host = document.createElement('div');
  await renderCardBlock(source, host, {
    theme: 'light',
    blockId: 'b1',
    editable: options.editable ?? true,
    host: { openFile: () => {}, previewFile: () => {}, documentProjectRoot: () => '/rig', projectRootById: () => null },
    commit: (next) => commits.push(next) > 0,
  });
  return { host, commits };
}

describe('a card', () => {
  it('draws each field by its shape: enum as a dropdown, a .md path as a link, words as chips', async () => {
    const { host } = await render(SOURCE);
    const select = host.querySelector<HTMLSelectElement>('[data-testid="card-field-status"]')!;
    expect([...select.options].map((o) => o.value)).toEqual(['supported', 'route', 'soon']);
    expect(select.value).toBe('route');
    expect(host.querySelector('a.card-block-link')!.getAttribute('href')).toBe('../providers/st.md');
    expect(host.querySelector('[data-testid="card-field-aliases-edit"]')!.textContent).toBe('TP-Link Tapo');
    expect(host.querySelector<HTMLInputElement>('[data-testid="card-field-cloud"]')!.type).toBe('checkbox');
  });

  it('a dropdown change rewrites one line and keeps the comment', async () => {
    const { host, commits } = await render(SOURCE);
    const select = host.querySelector<HTMLSelectElement>('[data-testid="card-field-status"]')!;
    select.value = 'soon';
    select.dispatchEvent(new Event('change'));
    const changed = commits[0]
      .trimEnd()
      .split('\n')
      .filter((line, i) => line !== SOURCE.split('\n')[i]);
    expect(changed).toEqual(['status: soon # through SmartThings']);
    // No re-render follows the card's own write: a second edit builds on the first.
    const cloud = host.querySelector<HTMLInputElement>('[data-testid="card-field-cloud"]')!;
    cloud.checked = true;
    cloud.dispatchEvent(new Event('change'));
    expect(commits[1]).toContain('status: soon');
    expect(commits[1]).toContain('cloud: true');
  });

  it('is read-only in a read-only host, and marks the fields its problems name', async () => {
    const { host } = await render(SOURCE, { editable: false, problems: ['status: Input should be one of the list'] });
    expect(host.querySelector<HTMLSelectElement>('[data-testid="card-field-status"]')!.disabled).toBe(true);
    expect(host.querySelector('[data-field="status"]')!.getAttribute('data-problem')).toBe('true');
    expect(host.querySelector('[data-testid="card-problems"]')!.textContent).toContain('one of the list');
    expect(host.querySelector('[data-testid="card-field-aliases"] .lw-card-tag-chip')!.textContent).toBe(
      'TP-Link Tapo',
    );
    const off = await render(SOURCE.replace('status: route', 'status: maybe'), {
      problems: ['status: not in the list'],
    });
    expect(off.host.querySelector('[data-testid="card-problems"]')).not.toBeNull();
    const status = off.host.querySelector<HTMLSelectElement>('[data-testid="card-field-status"]')!;
    expect(status.value).toBe('maybe');
    // Fixed from the card: the problems are asked again and cleared, with no re-render.
    vi.mocked(apiClient.post).mockResolvedValue({ ...FORM, problems: [] });
    status.value = 'soon';
    status.dispatchEvent(new Event('change'));
    await vi.waitFor(() => expect(off.host.querySelector('[data-testid="card-problems"]')).toBeNull());
  });

  it('never edits the head, and an emptied optional field leaves the YAML', () => {
    expect(applyCardEdit(SOURCE, 'kind', 'other')).toBe(SOURCE);
    expect(applyCardEdit(SOURCE, 'route', undefined)).not.toContain('route:');
  });
});
