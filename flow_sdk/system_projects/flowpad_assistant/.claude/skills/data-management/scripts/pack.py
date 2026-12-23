"""Pack dataset rows and their viewer into one self-contained, read-only HTML file.

    pack.py DATASET_FOLDER OUT.html [--keys k1,k2] [--match JSON] [--title TEXT]

Rows come through dm_ctl (never from the dataset's files). The viewer is the dataset's own
`application.web.viewer` (viewer contract v1), inlined with a small host that gives it
`h`, `render` and the collection/single layout Flowpad gives it.
"""
import argparse
import html
import json
import re
import subprocess
import sys
from pathlib import Path

DM = Path(__file__).with_name("dm_ctl.py")

HOST = r"""
const ROWS = JSON.parse(document.getElementById('rows').textContent)
const KIND = __KIND__
const src = document.getElementById('viewer').textContent
const { viewers, styles } = await import(URL.createObjectURL(new Blob([src], { type: 'text/javascript' })))
if (typeof styles === 'string') document.head.append(Object.assign(document.createElement('style'), { textContent: styles }))
function h(tag, attrs, ...kids) {
  const el = document.createElement(tag)
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v == null || v === false) continue
    if (k.startsWith('on') && typeof v === 'function') el.addEventListener(k.slice(2), v)
    else if (k in el && typeof v !== 'string') el[k] = v
    else el.setAttribute(k, v === true ? '' : v)
  }
  const add = c => { if (c == null || c === false) return; if (Array.isArray(c)) c.forEach(add); else el.append(c instanceof Node ? c : String(c)) }
  kids.forEach(add)
  return el
}
const ctx = { h, async render(el, req) { return mount(el, req.kind, 'single', req) } }
function mount(el, kind, show, req) {
  const v = viewers[kind]?.[show]
  if (!v) { el.replaceChildren(h('pre', {}, JSON.stringify(req.value ?? req.items, null, 2))); return {} }
  return v.mount(el, req, ctx)
}
const list = document.getElementById('list'), one = document.getElementById('one')
function select(i) {
  handle.select?.(i)
  mount(one, KIND, 'single', { kind: KIND, value: ROWS[i].input, mode: 'view' })
}
const handle = mount(list, KIND, 'collection', { kind: KIND, items: ROWS.map(r => r.input), selected: 0, on: (e, i) => e === 'select' && select(i) }) || {}
if (ROWS.length) select(0)
"""

PAGE = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{title}</title>
<style>
:root{{color-scheme:light dark;--bg:#fff;--fg:#1a1a1a;--rule:#0002}}
@media (prefers-color-scheme:dark){{:root{{--bg:#16181c;--fg:#e8e8e8;--rule:#fff2}}}}
body{{margin:0;background:var(--bg);color:var(--fg);font:14px/1.5 system-ui,sans-serif}}
header{{padding:16px 24px;border-bottom:1px solid var(--rule)}} header h1{{margin:0;font-size:18px}} header small{{opacity:.7}}
main{{display:grid;grid-template-columns:minmax(320px,1fr) minmax(360px,1.2fr);gap:24px;padding:16px 24px}}
@media (max-width:900px){{main{{grid-template-columns:1fr}}}}
</style></head><body>
<header><h1>{title}</h1><small>{subtitle}</small></header>
<main><div id="list"></div><div id="one"></div></main>
<script type="application/json" id="rows">{rows}</script>
<script type="text/plain" id="viewer">{viewer}</script>
<script type="module">
{host}
</script></body></html>
"""


def dm(*args):
    out = subprocess.run([sys.executable, str(DM), *args], capture_output=True, text=True)
    data = json.loads(out.stdout or "{}")
    if not data.get("ok"):
        sys.exit(f"dm_ctl {args[0]} failed: {data.get('error') or out.stderr.strip()[-400:]}")
    return data


def find_viewer(folder: Path, kinds):
    """The nearest viewer: the dataset's own apps first, then each folder up to the project root."""
    for root in (folder, *folder.parents):
        for spec in sorted(root.glob("agentic-assets/webapp/*/webapp.json")):
            app = json.loads(spec.read_text())
            if app.get("kind") != "application.web.viewer":
                continue
            for view in app.get("views", []):
                if view.get("kind") in kinds and "collection" in view.get("shows", []):
                    return view["kind"], spec.parent / app.get("module", "viewer.js")
        if (root / "flow.json").exists():
            break
    sys.exit(f"no viewer with a collection view for {sorted(kinds)}")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("dataset")
    p.add_argument("out")
    p.add_argument("--keys")
    p.add_argument("--match")
    p.add_argument("--title")
    a = p.parse_args()
    folder = Path(a.dataset).resolve()
    keys = set(a.keys.split(",")) if a.keys else None
    match = a.match or (json.dumps({"op": "$IN", "operands": ["key", sorted(keys)]}) if keys else None)
    rows = dm("ds-rows", str(folder), *(["--match", match] if match else []), "--limit", "1000")
    if rows.get("problems"):
        sys.exit(f"dataset has broken rows, fix them first: {rows['problems']}")
    picked = [{"key": r["key"], "input": r["input"]} for r in rows["rows"]]
    if rows.get("total", len(picked)) > len(picked):
        sys.exit(f"{rows['total']} rows match, more than one pack holds ({len(picked)}): narrow --match")
    if keys and (missing := keys - {r["key"] for r in picked}):
        sys.exit(f"keys not found: {sorted(missing)}")
    meta = json.loads((folder / "dataset.json").read_text())["metadata"]
    kinds = {meta.get("spec"), *(r["kind"] for r in rows["rows"] if r.get("kind"))} - {None}
    kind, module = find_viewer(folder, kinds)
    viewer = re.sub(r"</(script)", r"<\\/\1", module.read_text(), flags=re.I)
    title = a.title or meta.get("title", folder.name)
    Path(a.out).write_text(PAGE.format(
        title=html.escape(title),
        subtitle=html.escape(f"{len(picked)} rows · read-only copy"),
        rows=json.dumps(picked, ensure_ascii=False).replace("</", "<\\/"),
        viewer=viewer,
        host=HOST.replace("__KIND__", json.dumps(kind)),
    ))
    print(json.dumps({"ok": True, "out": str(Path(a.out).resolve()), "rows": len(picked), "viewer": str(module), "kind": kind}))


if __name__ == "__main__":
    main()
