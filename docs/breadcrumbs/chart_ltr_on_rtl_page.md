---
id: 16446e5b-b076-4993-aad6-e91173223c1a
title: A chart keeps its left-to-right layout on an RTL page
tags:
- breadcrumb.test.chart_ltr_on_rtl_page.rules
description: Charts are laid out left to right in fixed coordinates. The chart svg sets direction: ltr, so a Hebrew page does not flip text anchors and punctuation.
---
# A chart keeps its left-to-right layout on an RTL page

> Ground truth. Proven by the fix 91b821bc8 (FLOWPAD-2374): the bound test fails without `direction: 'ltr'` in CHART_SVG_STYLE and passes with it. Do not edit without the user's approval.

```test_debug
tag: breadcrumb.test.chart_ltr_on_rtl_page.rules
sites:
  - rel_path: "ui/tests/unit/sequence-chart-rtl.test.tsx"
    line: 26
    note: "FAILING? read this tag's rules before touching CHART_SVG_STYLE's direction in chartBase.tsx"
proven: '2026-11-30' · FLOWPAD-2374
statements:
  - text: The chart svg's style has direction ltr, whatever the page's direction.
```

## Expected behavior

On a page with `<html dir="rtl">` (the Hebrew UI) a sequence chart reads exactly as it does in English: each
participant's name starts after its icon, and `/rca` reads `/rca`.

## Internals

* `ui/src/components/assets/editor/chart/chartBase.tsx`: `CHART_SVG_STYLE` is the one svg style every chart type
  uses, and it carries `direction: 'ltr'`.
* Coordinates are computed left to right (`layoutSequence` in `SequenceChartView.tsx`); only the svg's text
  direction could flip them.

## Invariants

* SVG `text-anchor: start` follows the inherited `direction`. A chart in fixed coordinates must pin it.

## Failure modes

* **Before the fix:** under RTL, `start` meant the right end, so names ran over their icons and were cut, and
  punctuation moved to the other side (`rca/`).
