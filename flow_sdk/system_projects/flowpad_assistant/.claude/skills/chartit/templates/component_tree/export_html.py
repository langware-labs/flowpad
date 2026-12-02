"""Write a component-tree chart as ONE self-contained HTML file.

Usage: python3 -I export_html.py <chart folder> [--out <file.html>]

Reads component_tree.json: components, each optionally `contains` other components by id. A
component's level is 1 when it contains nothing, else one more than its deepest part — so the
building blocks stand on the left and every column to the right is built from the ones before it.
A component's `properties` are its primitive fields; a component with `ref` comes from another chart and
is drawn with Open ↗ (to `../<ref>/<ref>.html`, the sibling chart's own HTML copy).
Uses chartit's shared page (export_page.py): same header, Diagram / Table, zoom, themes. Prints one
JSON line. Standard library only.
"""

import importlib.util
import json
import os
import sys
from pathlib import Path

_spec = importlib.util.spec_from_file_location("export_page", Path(__file__).resolve().parents[1] / "export_page.py")
shared = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(shared)
text, esc, wrap = shared.text, shared.esc, shared.wrap

# The project a chart is in is found as the checks find it (the flowchart check's own lookup).
_spec = importlib.util.spec_from_file_location(
    "check_flowchart", Path(__file__).resolve().parents[1] / "flowchart" / "check_flowchart.py")
_flow = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_flow)

SOURCE = "component_tree.json"
CW, GX, M, TOP = 236, 96, 28, 76  # card width, gap between columns, margin, room for the column heads
HEAD, ROW, PAD, GY, PROW = 50, 26, 10, 18, 20  # card head, one part's row, bottom padding, gap between cards
SLOTS = ["value", "store", "spec", "driver", "runtime", "project"]
STATUS = {"broken": "Breaks", "duplicate": "Twice"}

LIGHT = {**shared.LIGHT, "--k-value": "#2a78d6", "--k-store": "#1b9aaa", "--k-spec": "#7c5cd6",
         "--k-driver": "#e07a1f", "--k-runtime": "#2f9e5b", "--k-project": "#52514e",
         "--bad": "#d1242f", "--twice": "#c76a00", "--band": "#f7f6f3"}
DARK = {**shared.DARK, "--k-value": "#3987e5", "--k-store": "#2bb3c4", "--k-spec": "#9a80ee",
        "--k-driver": "#f0913a", "--k-runtime": "#3fb672", "--k-project": "#a3a29b",
        "--bad": "#f2545b", "--twice": "#e89a3c", "--band": "#171716"}


def _place(place: str, folder: Path, root: Path) -> dict:
    """A ``where`` entry as a link: a URL as it is; a project path ``path[:line]`` relative to the chart's HTML,
    the line as ``#L<line>``."""
    href = place
    if not place.startswith(("http://", "https://")):
        path, _, line = place.partition(":")
        href = os.path.relpath(root / path, folder).replace(os.sep, "/") + (f"#L{line}" if line else "")
    return {"label": place, "href": href}


def _link(place: dict, inner: str) -> str:
    """A place as a link that opens in a new tab: the badge and the Table view's Where cell."""
    return f'<a class="goto" href="{esc(place["href"])}" target="_blank" rel="noopener">{inner}</a>'


def read(folder: Path) -> dict:
    data = shared.read_json(folder, SOURCE)
    comps = [c for c in data.get("components") or [] if isinstance(c, dict) and text(c.get("id"))]
    ids = {c["id"] for c in comps}
    root = _flow.project_root(folder)
    for c in comps:
        c["props"] = [_prop(p) for p in c.get("properties") or []]
        c["ref"] = text(c.get("ref"))
        c["where"] = [_place(text(w), folder, root) for w in c.get("where") or [] if text(w)]
        c["contains"] = [i for i in c.get("contains") or [] if i in ids]
        if bad := [i for i in c.get("contains") or [] if i not in ids]:
            raise ValueError(f"{c['id']} contains unknown {bad}")
    return {**shared.heading(folder, data), "components": comps,
            "levels": data.get("levels") or [], "kinds": data.get("kinds") or {}}


def _prop(p) -> dict:
    """A property is a primitive field, written ``"name: type"``."""
    name, _, kind = str(p).partition(":")
    return {"name": name.strip(), "type": kind.strip()}


def _fit(s: str, room: int) -> str:
    """A property's type cut to the room its name leaves on the row; the full text is in the Table view."""
    room = max(room, 4)
    return s if len(s) <= room else s[: room - 1] + "…"


def levels(comps: list[dict]) -> dict:
    by = {c["id"]: c for c in comps}
    memo: dict = {}

    def lv(i: str, seen: tuple = ()) -> int:
        if i in seen:
            raise ValueError(f"{i} contains itself")
        if i not in memo:
            memo[i] = 1 + max((lv(k, seen + (i,)) for k in by[i]["contains"]), default=0)
        return memo[i]

    return {c["id"]: lv(c["id"]) for c in comps}


def layout(value: dict) -> dict:
    comps = value["components"]
    lv = levels(comps)
    depth = max(lv.values())
    boxes: dict = {}
    for level in range(1, depth + 1):
        col = [c for c in comps if lv[c["id"]] == level]
        if level > 1:  # sit near its parts: order by the mean height of what it contains
            col.sort(key=lambda c: sum(boxes[k]["cy"] for k in c["contains"]) / len(c["contains"]))
        x, y = M + (level - 1) * (CW + GX), TOP
        for c in col:
            props = len(c["props"]) * PROW + (6 if c["props"] else 0)
            parts_y = y + HEAD + props + (16 if c["props"] and c["contains"] else 0)
            h = parts_y - y + len(c["contains"]) * ROW + (PAD if c["contains"] or c["props"] else 0)
            boxes[c["id"]] = {"c": c, "x": x, "y": y, "h": h, "cy": y + h / 2, "level": level, "py": parts_y}
            y += h + GY
    height = max(b["y"] + b["h"] for b in boxes.values()) + M
    return {"boxes": boxes, "depth": depth, "width": M * 2 + 120 + depth * CW + (depth - 1) * GX, "height": height}


def render(value: dict) -> str:
    lay = layout(value)
    boxes, depth = lay["boxes"], lay["depth"]
    names = value["levels"]
    kinds = value["kinds"]

    bands, heads = [], []
    for level in range(1, depth + 1):
        x = M + (level - 1) * (CW + GX)
        count = sum(1 for b in boxes.values() if b["level"] == level)
        if level % 2 == 0:
            bands.append(f'<rect class="band" x="{x - GX / 2}" y="0" width="{CW + GX}" height="{lay["height"]}"/>')
        name = names[level - 1] if level - 1 < len(names) else ("Building blocks" if level == 1 else "")
        heads.append(
            f'<g class="colhead"><circle cx="{x + 11}" cy="30" r="11"/><text class="lvn" x="{x + 11}" y="30.5">{level}</text>'
            f'<text class="lvname" x="{x + 30}" y="27">{esc(name or f"Level {level}")}</text>'
            f'<text class="lvsub" x="{x + 30}" y="44">{count} part{"s" if count != 1 else ""}'
            f'{" · contains nothing" if level == 1 else f" · up to {level - 1} deep"}</text></g>')

    links, cards = [], []
    for b in boxes.values():
        c, x, y = b["c"], b["x"], b["y"]
        for n, k in enumerate(c["contains"]):
            ch = boxes[k]
            x1, y1 = ch["x"] + CW, ch["y"] + 25
            x2, y2 = x, b["py"] + n * ROW + ROW / 2
            mx = (x1 + x2) / 2
            links.append(f'<path class="link" data-from="{esc(k)}" data-to="{esc(c["id"])}" '
                         f'd="M{x1},{y1} C{mx},{y1} {mx},{y2} {x2 - 2},{y2}"/>')
        kind = c.get("kind") if c.get("kind") in SLOTS else "value"
        parts = f" · {len(c['contains'])} part{'s' if len(c['contains']) != 1 else ''}" if c["contains"] else ""
        status = c.get("status") if c.get("status") in STATUS else ""
        py = b["py"]
        props = "".join(
            f'<g class="prop"><text class="pn" x="{x + 16}" y="{y + HEAD + n * PROW + 12}">{esc(p["name"])}</text>'
            f'<text class="pt" x="{x + CW - 14}" y="{y + HEAD + n * PROW + 12}">{esc(_fit(p["type"], 29 - len(p["name"])))}</text></g>'
            for n, p in enumerate(c["props"]))
        if c["props"]:
            props = f'<line class="sep" x1="{x + 12}" x2="{x + CW - 12}" y1="{y + HEAD - 6}" y2="{y + HEAD - 6}"/>' + props
        if c["props"] and c["contains"]:
            props += f'<text class="sec" x="{x + 16}" y="{py - 5}">PARTS</text>'
        ref = (f'<a href="../{esc(c["ref"])}/{esc(c["ref"])}.html" class="open"><rect x="{x + CW - 70}" y="{y + 10}" width="60" height="18" rx="9"/>'
               f'<text x="{x + CW - 40}" y="{y + 19.5}">Open ↗</text></a>') if c["ref"] else ""
        rows = "".join(
            f'<g class="part" data-part="{esc(k)}" data-in="{esc(c["id"])}"><rect x="{x + 10}" y="{py + n * ROW}" width="{CW - 20}" height="{ROW - 4}" rx="6"/>'
            f'<circle class="kdot k-{esc(boxes[k]["c"].get("kind", "value"))}" cx="{x + 22}" cy="{py + n * ROW + (ROW - 4) / 2}" r="3.5"/>'
            f'<text x="{x + 32}" y="{py + n * ROW + (ROW - 4) / 2 + 0.5}">{esc(boxes[k]["c"]["label"])}</text></g>'
            for n, k in enumerate(c["contains"]))
        # The mark is a link to the first place it is about; every place is in the tooltip and the Table view.
        first = c["where"][0] if c["where"] else None
        tag = (f'<g class="tag {status}"><rect x="{x + CW - 62}" y="{y + 10}" width="52" height="18" rx="9"/>'
               f'<text x="{x + CW - 36}" y="{y + 19.5}">{STATUS[status]}</text></g>') if status else ""
        if tag and first:
            tag = _link(first, f'<title>{esc(first["label"])}</title>{tag}')
        cards.append(
            f'<g class="card {status}{" ref" if c["ref"] else ""}" data-id="{esc(c["id"])}" tabindex="0">'
            f'<rect class="body" x="{x}" y="{y}" width="{CW}" height="{b["h"]}" rx="12"/>'
            f'<rect class="bar k-{kind}" x="{x}" y="{y + 12}" width="3" height="24" rx="1.5"/>'
            f'<text class="name" x="{x + 16}" y="{y + 22}">{esc(c["label"])}</text>'
            f'<text class="kind" x="{x + 16}" y="{y + 38}">{esc(kinds.get(kind, kind.title()))}'
            f'{parts}</text>'
            f'{tag}{ref}{props}{rows}</g>')

    parents: dict = {}
    for b in boxes.values():
        for k in b["c"]["contains"]:
            parents.setdefault(k, []).append(b["c"]["id"])
    info = {i: {"label": b["c"]["label"], "kind": kinds.get(b["c"].get("kind", ""), b["c"].get("kind", "")),
                "level": b["level"], "note": text(b["c"].get("note")), "status": STATUS.get(b["c"].get("status", ""), ""),
                "ref": b["c"]["ref"], "where": b["c"]["where"], "props": b["c"]["props"], "down": b["c"]["contains"], "up": parents.get(i, [])} for i, b in boxes.items()}
    table = "".join(
        f'<tr><td>{b["level"]}</td><td>{esc(b["c"]["label"])}</td><td>{esc(info[i]["kind"])}</td>'
        f'<td>{esc(", ".join(p["name"] + (": " + p["type"] if p["type"] else "") for p in b["c"]["props"]))}</td>'
        f'<td>{esc(", ".join(boxes[k]["c"]["label"] for k in b["c"]["contains"]))}</td>'
        f'<td>{esc(", ".join(boxes[p]["c"]["label"] for p in parents.get(i, [])))}</td>'
        f'<td>{esc(info[i]["status"])}</td>'
        f'<td>{"<br>".join(_link(w, esc(w["label"])) for w in b["c"]["where"])}</td>'
        f'<td>{esc(info[i]["note"])}</td></tr>'
        for i, b in sorted(boxes.items(), key=lambda kv: (kv[1]["level"], kv[1]["y"])))
    broken = sum(1 for b in boxes.values() if b["c"].get("status") == "broken")
    twice = sum(1 for b in boxes.values() if b["c"].get("status") == "duplicate")
    legend = "".join(f'<span><i class="k-{k}"></i>{esc(kinds.get(k, k.title()))}</span>' for k in SLOTS
                     if any(b["c"].get("kind") == k for b in boxes.values()))
    marks = {
        "__SUMMARY__": f"{len(boxes)} components · {depth} levels · {broken} break · {twice} done twice",
        "__BANDS__": "".join(bands), "__HEADS__": "".join(heads),
        "__LINKS__": "".join(links), "__CARDS__": "".join(cards), "__TABLE__": table, "__LEGEND__": legend,
        "__W__": str(lay["width"]), "__H__": f'{lay["height"]:.0f}',
        "__INFO__": json.dumps(info).replace("<", "\\u003c"),
    }
    return shared.fill(PAGE, value, LIGHT, DARK, marks)


PAGE = shared.page("""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>__TITLE__</title>
<style>
__THEME__
__SHELL_CSS__
.band{fill:var(--band)}
.colhead circle{fill:var(--surface-2);stroke:var(--hairline-strong)}
.lvn{fill:var(--text-primary);font-size:11px;font-weight:700;text-anchor:middle;dominant-baseline:central}
.lvname{fill:var(--text-primary);font-size:13px;font-weight:600}
.lvsub{fill:var(--text-muted);font-size:11px}
.link{fill:none;stroke:var(--hairline-strong);stroke-width:1.25;transition:opacity .15s}
.card .body{fill:var(--surface-1);stroke:var(--hairline-strong);stroke-width:1}
.card.broken .body{stroke:var(--bad);stroke-width:1.5;stroke-dasharray:5 4}
.card.duplicate .body{stroke:var(--twice);stroke-width:1.5}
.card .name{fill:var(--text-primary);font-size:14px;font-weight:600}
.card .kind{fill:var(--text-muted);font-size:11.5px}
.part rect{fill:var(--surface-2)}
.sep{stroke:var(--hairline)}
.pn{fill:var(--text-secondary);font:12px ui-monospace,SFMono-Regular,Menlo,monospace}
.pt{fill:var(--text-muted);font:11.5px ui-monospace,SFMono-Regular,Menlo,monospace;text-anchor:end}
.sec{fill:var(--text-muted);font-size:9.5px;font-weight:700;letter-spacing:.08em}
.card.ref .body{stroke:var(--focus);stroke-dasharray:6 4}
.open rect{fill:color-mix(in srgb,var(--focus) 12%,var(--surface-1));stroke:var(--focus)}
.open text{fill:var(--focus);font-size:10.5px;font-weight:700;text-anchor:middle;dominant-baseline:central}
.open:hover rect{fill:color-mix(in srgb,var(--focus) 24%,var(--surface-1))}
.part text{fill:var(--text-secondary);font-size:12px;dominant-baseline:central}
.tag rect{fill:none;stroke-width:1}.tag text{font-size:10.5px;font-weight:700;text-anchor:middle;dominant-baseline:central;letter-spacing:.02em}
.goto{cursor:pointer}.goto:hover rect{fill:color-mix(in srgb,currentColor 0%,var(--surface-2))}.goto:hover text{text-decoration:underline}
.tip-where a{display:block;color:var(--focus);font:11.5px ui-monospace,SFMono-Regular,Menlo,monospace;text-decoration:none;margin-top:2px}
.tag.broken rect{stroke:var(--bad)}.tag.broken text{fill:var(--bad)}
.tag.duplicate rect{stroke:var(--twice)}.tag.duplicate text{fill:var(--twice)}
.k-value{fill:var(--k-value)}.k-store{fill:var(--k-store)}.k-spec{fill:var(--k-spec)}.k-driver{fill:var(--k-driver)}.k-runtime{fill:var(--k-runtime)}.k-project{fill:var(--k-project)}
.card,.link{transition:opacity .15s}
svg.focus .card:not(.hot),svg.focus .link:not(.hot){opacity:.18}
.link.hot{stroke:var(--focus);stroke-width:2}
.card.hot .body{stroke:var(--focus)}
.card.me .body{stroke-width:2.5}
.card:focus{outline:none}
.part{cursor:default}.prop:hover .pn,.prop:hover .pt{fill:var(--focus)}
svg.focus .card.row-of{opacity:1}svg.focus .card.row-of .part:not(.hot),svg.focus .card.row-of .prop,svg.focus .card.row-of .name,svg.focus .card.row-of .kind,svg.focus .card.row-of .sec,svg.focus .card.row-of .tag,svg.focus .card.row-of .bar{opacity:.35}
.part.hot rect{fill:color-mix(in srgb,var(--focus) 16%,var(--surface-2))}
.legend{display:flex;flex-wrap:wrap;gap:14px;margin:10px 2px 0;font-size:12px;color:var(--text-secondary)}
.legend i{display:inline-block;width:8px;height:8px;border-radius:50%;margin-right:6px;background:currentColor}
.legend i.k-value{color:var(--k-value)}.legend i.k-store{color:var(--k-store)}.legend i.k-spec{color:var(--k-spec)}.legend i.k-driver{color:var(--k-driver)}.legend i.k-runtime{color:var(--k-runtime)}.legend i.k-project{color:var(--k-project)}
.legend .s{border:1px dashed var(--bad);color:var(--bad);border-radius:9px;padding:0 8px}.legend .r{border:1px dashed var(--focus);color:var(--focus);border-radius:9px;padding:0 8px}.legend .t{border:1px solid var(--twice);color:var(--twice);border-radius:9px;padding:0 8px}
body.table .canvas,body.table .legend{display:none}
</style></head>
<body><div class="page">
__HEADER__
<div class="canvas">__ZOOM__
<svg id="svg" xmlns="http://www.w3.org/2000/svg" role="img" aria-label="__TITLE__">
<g>__BANDS__</g><g>__HEADS__</g><g>__LINKS__</g><g>__CARDS__</g></svg></div>
<div class="legend">__LEGEND__<span class="s">Breaks</span><span class="t">Twice</span><span class="r">From another chart</span><span>Hover a part: what it is made of and what it is part of · click Breaks / Twice: the code</span></div>
<div class="tablebox"><table><thead><tr><th>Level</th><th>Component</th><th>Kind</th><th>Properties</th><th>Contains</th><th>Part of</th><th>Status</th><th>Where</th><th>Note</th></tr></thead><tbody>__TABLE__</tbody></table></div>
</div><div id="tip" role="tooltip"></div>
<script>
const W=__W__,H=__H__,INFO=__INFO__;
__SHELL_JS__
const walk=(id,dir,out)=>{for(const n of INFO[id][dir])if(!out.has(n)){out.add(n);walk(n,dir,out)}return out};
let lit=null;
const clear=()=>document.querySelectorAll('.hot,.me,.row-of').forEach(x=>x.classList.remove('hot','me','row-of'));
const light=id=>{if(id===lit)return;lit=id;clear();svg.classList.toggle('focus',!!id);if(!id)return;
  const set=new Set([id,...walk(id,'down',new Set()),...walk(id,'up',new Set())]);
  document.querySelectorAll('.card').forEach(e=>{if(set.has(e.dataset.id))e.classList.add('hot');if(e.dataset.id===id)e.classList.add('me')});
  document.querySelectorAll('.link').forEach(e=>{if(set.has(e.dataset.from)&&set.has(e.dataset.to))e.classList.add('hot')});
  document.querySelectorAll('.part').forEach(e=>{if(set.has(e.dataset.part))e.classList.add('hot')})};
document.querySelectorAll('.open,.goto').forEach(a=>a.addEventListener('pointerdown',e=>e.stopPropagation()));
// A part row lights ONE field: that row, its link, and the part it names with what that part is made of.
document.querySelectorAll('.part').forEach(row=>{
  const on=e=>{e.stopPropagation();if(drag)return;const k=row.dataset.part,p=row.dataset.in,key=p+'>'+k;tip.style.display='none';
    if(lit===key)return;lit=key;clear();svg.classList.add('focus');
    const set=new Set([k,...walk(k,'down',new Set())]);
    document.querySelectorAll('.card').forEach(x=>{if(set.has(x.dataset.id))x.classList.add('hot');if(x.dataset.id===p)x.classList.add('row-of')});
    document.querySelectorAll('.link').forEach(x=>{if((x.dataset.from===k&&x.dataset.to===p)||(set.has(x.dataset.from)&&set.has(x.dataset.to)))x.classList.add('hot')});
    row.classList.add('hot')};
  row.addEventListener('pointermove',on);row.addEventListener('pointerleave',()=>{lit=null;clear();svg.classList.remove('focus')})});
document.querySelectorAll('.card').forEach(el=>{
  const show=e=>{if(drag)return;const i=INFO[el.dataset.id];
    if(lit!==el.dataset.id)tip.innerHTML='<b>'+esc(i.label)+'</b><span class="k">Level '+i.level+' · '+esc(i.kind)+(i.status?' · '+esc(i.status):'')+'</span>'+(i.ref?'<span class="k">From chart '+esc(i.ref)+'</span>':'')+(i.note?'<span class="n">'+esc(i.note)+'</span>':'')+(i.where.length?'<span class="tip-where">'+i.where.map(w=>'<a href="'+esc(w.href)+'" target="_blank" rel="noopener">'+esc(w.label)+'</a>').join('')+'</span>':'');
    light(el.dataset.id);tip.style.display='block';tip.style.left=Math.min(innerWidth-328,e.clientX+14)+'px';tip.style.top=Math.max(8,e.clientY-72)+'px'};
  const hide=()=>{tip.style.display='none';light(null)};
  el.addEventListener('pointermove',show);el.addEventListener('pointerleave',hide);
  el.addEventListener('focus',()=>{const r=el.getBoundingClientRect();show({clientX:r.right,clientY:r.top+72})});el.addEventListener('blur',hide)});
</script></body></html>
""")


def main(argv: list[str]) -> int:
    return shared.run(argv, __doc__, SOURCE, "components", read, render)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
