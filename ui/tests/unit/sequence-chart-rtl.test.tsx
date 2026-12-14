/**
 * A sequence chart is laid out left to right in fixed coordinates. On an RTL (Hebrew) page the svg keeps
 * `direction: ltr` -- without it, `text-anchor: start` meant the right end, names ran over their icons and `/rca`
 * read `rca/`.
 */
import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router';
import { afterEach, expect, it, vi } from 'vitest';

vi.mock('@src/navigation/useDockNavigation', () => ({
  useDockNavigation: () => ({ navigation: { openDock: vi.fn() } }),
}));

const { SequenceChartView } = await import('@src/components/assets/editor/chart/SequenceChartView');

afterEach(() => document.documentElement.removeAttribute('dir'));

const VALUE = {
  participants: [
    { id: 'u', label: 'משתמש' },
    { id: 'a', label: 'API' },
  ],
  messages: [{ id: 'm1', from: 'u', to: 'a', label: '/rca' }],
};

// flowpad:capsule tag
// version: 1
// data:
//   tags:
//     breadcrumb.test.chart_ltr_on_rtl_page.rules: FAILING? read this tag's rules before
//       touching CHART_SVG_STYLE's direction in chartBase.tsx
// flowpad:endcapsule tag
it('keeps its left-to-right layout on an RTL page', async () => {
  document.documentElement.dir = 'rtl';
  const fsRef = {
    path: '/w/p/agentic-assets/chart/c',
    child: (name: string) => ({
      path: `/w/p/agentic-assets/chart/c/${name}`,
      readIfExists: () => Promise.resolve(name === 'chart.json' ? JSON.stringify(VALUE) : null),
      write: vi.fn(async () => {}),
    }),
    open: vi.fn(),
  } as unknown as import('@sdk').FSRef;
  const chart = { name: 'c', scope: 'p', typeId: { toString: () => 'chart-1' } } as unknown as import('@sdk').Chart;
  render(
    <MemoryRouter>
      <SequenceChartView fsRef={fsRef} chart={chart} projectId="22222222-2222-4222-8222-222222222222" />
    </MemoryRouter>,
  );
  expect((await screen.findByTestId('chart-sequence-svg')).style.direction).toBe('ltr');
});
