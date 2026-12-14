import {
  clearFenceRenderers,
  getFenceRenderer,
  registerFenceRenderer,
  registerLazyFenceRenderer,
  type FenceRenderer,
} from '@src/components/milkdown-editor/plugins/fence-render/registry';
import { afterEach, describe, expect, it, vi } from 'vitest';

function renderer(language: string): FenceRenderer {
  return { language, tabLabel: language, render: () => {} };
}

afterEach(() => clearFenceRenderers());

describe('fence renderer registry', () => {
  it('returns the renderer registered for a language', () => {
    const mermaid = renderer('mermaid');
    registerFenceRenderer(mermaid);
    expect(getFenceRenderer('mermaid')).toBe(mermaid);
  });

  /*
   * The whole fallback path hangs off this returning undefined: `undefined`
   * is what makes the NodeView emit a plain `pre > code` instead of the tab
   * strip, so every unregistered language keeps behaving as it did before the
   * plugin existed.
   */
  it('returns undefined for an unregistered language', () => {
    registerFenceRenderer(renderer('mermaid'));
    expect(getFenceRenderer('python')).toBeUndefined();
  });

  it('returns undefined for a fence with no info string', () => {
    registerFenceRenderer(renderer('mermaid'));
    // A bare ``` fence parses to `language: ''`, which must not match.
    expect(getFenceRenderer('')).toBeUndefined();
    expect(getFenceRenderer(null)).toBeUndefined();
    expect(getFenceRenderer(undefined)).toBeUndefined();
  });

  it('is case- and whitespace-sensitive: only the exact info string matches', () => {
    registerFenceRenderer(renderer('mermaid'));
    expect(getFenceRenderer('Mermaid')).toBeUndefined();
    expect(getFenceRenderer('mermaid ')).toBeUndefined();
  });

  it('lets a later registration replace an earlier one for the same language', () => {
    registerFenceRenderer(renderer('mermaid'));
    const replacement = renderer('mermaid');
    registerFenceRenderer(replacement);
    expect(getFenceRenderer('mermaid')).toBe(replacement);
  });

  it('registers a lazy renderer without calling its loader until ensureLoaded runs', async () => {
    const concrete = renderer('interface');
    const load = vi.fn(async () => {
      registerFenceRenderer(concrete);
    });

    registerLazyFenceRenderer({ language: 'interface', tabLabel: 'Interface', layout: 'block' }, load);
    const placeholder = getFenceRenderer('interface');
    expect(placeholder).toBeDefined();
    expect(placeholder?.tabLabel).toBe('Interface');
    expect(load).not.toHaveBeenCalled();

    const [first, second] = await Promise.all([placeholder!.ensureLoaded!(), placeholder!.ensureLoaded!()]);
    expect(load).toHaveBeenCalledTimes(1);
    expect(first).toBe(concrete);
    expect(second).toBe(concrete);
    expect(getFenceRenderer('interface')).toBe(concrete);
  });

  it('does not overwrite an already-registered concrete renderer with a lazy placeholder', () => {
    const concrete = renderer('card');
    registerFenceRenderer(concrete);
    const load = vi.fn(async () => {});

    registerLazyFenceRenderer({ language: 'card', tabLabel: 'Card', layout: 'block' }, load);
    expect(getFenceRenderer('card')).toBe(concrete);
    expect(load).not.toHaveBeenCalled();
  });
});
