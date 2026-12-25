#!/usr/bin/env python3
"""preview.py <folder> -- write <folder>/preview.html: its *.svg at real size, on light and on dark."""

import sys
from html import escape
from pathlib import Path

STYLE = """
:root { --bg: #fff; --fg: #18181b; --muted: #71717a; --line: #e4e4e7; }
@media (prefers-color-scheme: dark) { :root { --bg: #0a0a0a; --fg: #fafafa; --muted: #a1a1aa; --line: #27272a; } }
.dark { --bg: #0a0a0a; --fg: #fafafa; --muted: #a1a1aa; --line: #27272a; }
body { margin: 0; padding: 32px; background: var(--bg); color: var(--fg); font: 14px/1.4 system-ui, sans-serif; }
main { display: flex; flex-wrap: wrap; gap: 20px; }
figure { margin: 0; border: 1px solid var(--line); border-radius: 14px; overflow: hidden; width: 240px; }
figcaption { padding: 10px 14px; font-weight: 600; font-size: 16px; }
.ground { display: flex; align-items: center; gap: 18px; padding: 18px; }
.light { background: #fff; color: #18181b; }
.night { background: #0a0a0a; color: #fafafa; }
.tab { display: inline-flex; align-items: center; gap: 8px; font-size: 13px; }
svg { display: block; flex: none; }
.big svg { width: 64px; height: 64px; }
.small svg { width: 24px; height: 24px; }
.tab svg { width: 14px; height: 14px; }
"""


def main() -> None:
    folder = Path(sys.argv[1])
    figures = []
    for path in sorted(folder.glob("*.svg")):
        svg = path.read_text(encoding="utf-8")
        row = f'<span class="big">{svg}</span><span class="small">{svg}</span><span class="tab">{svg}Tab</span>'
        grounds = "".join(f'<div class="ground {ground}">{row}</div>' for ground in ("light", "night"))
        figures.append(f"<figure><figcaption>{escape(path.stem)}</figcaption>{grounds}</figure>")
    if not figures:
        sys.exit(f"no .svg in {folder}")
    out = folder / "preview.html"
    out.write_text(
        f'<!doctype html><html><head><meta charset="utf-8"><title>Icons</title><style>{STYLE}</style></head>'
        f"<body><main>{''.join(figures)}</main></body></html>",
        encoding="utf-8",
    )
    print(out)


if __name__ == "__main__":
    main()
