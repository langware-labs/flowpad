import { describe, expect, it, vi } from 'vitest';
import { FSRef, TypeId } from '@sdk';
import { pointerForAppLink, resolveSmartLink } from '@src/components/assets/editor/markdown/smart-link';

vi.mock('@sdk/services/search-service', () => ({ searchRecords: async () => ({ results: [] }) }));

describe('markdown in-app link', () => {
  it('opens the record, not a file named after the route', () => {
    expect(pointerForAppLink('/dock/assets/editor/markdown/typeid/markdown-b173e37b-1f99-5c17-b5d1-c7aa93c29c6d')?.pointer).toBe(
      'editor/markdown/typeid/markdown-b173e37b-1f99-5c17-b5d1-c7aa93c29c6d',
    );
  });

  it('leaves a plain /path to the file handler', () => {
    expect(pointerForAppLink('/docs/arch.md')).toBeNull();
  });
});

describe('markdown relative link', () => {
  it('a doc opened by its entity id resolves from its file on this machine', async () => {
    const exists = vi.spyOn(FSRef.prototype, 'exists').mockImplementation(async function (this: FSRef) {
      return this.path === 'r/devices/providers/st.md';
    });
    const byId = new FSRef('tapo.md', new TypeId('markdown', '35507907-4ff2-4642-97bf-136df9281007'));
    const answer = await resolveSmartLink(byId, '../providers/st.md', 'markdown', '/r/devices/brands/tapo.md');
    expect(answer.kind === 'open' && answer.pointer.pointer).toContain('/r/devices/providers/st.md');
    expect((await resolveSmartLink(byId, '../providers/st.md', 'markdown')).kind).toBe('suggest');
    exists.mockRestore();
  });
});
