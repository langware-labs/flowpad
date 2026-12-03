# component_tree — what a thing is made of, from building blocks to the whole

A chart type of the chartit skill: read `../SKILL.md` first — it sets the folder, the shared rules and how a
chart is indexed, linked, shown and verified. This file adds only what a `component_tree` chart needs.

The file: `component_tree.json`, checked against `chartit.component_tree`. Start from
`templates/component_tree/example.component_tree.json`.

```json
{"title": "What an order is made of",
 "levels": ["Building blocks", "Lines", "The order"],
 "kinds": {"value": "Value", "spec": "Record", "runtime": "Service"},
 "components": [
   {"id": "money", "label": "Money", "kind": "value", "properties": ["amount: decimal", "currency: ISO 4217"]},
   {"id": "sku", "label": "Product", "kind": "spec", "properties": ["sku: string"], "ref": "product-catalog"},
   {"id": "line", "label": "Order line", "kind": "spec", "contains": ["sku", "money"], "properties": ["quantity: int"]},
   {"id": "order", "label": "Order", "kind": "spec", "contains": ["line"], "status": "broken", "where": ["shop/orders.py:88"],
    "note": "A declined card leaves the order open · orders.py:88"}]}
```

How it reads — left to right, by nesting:

- **The level is computed, never written.** A component that contains nothing is level 1 (the building
  blocks, the leftmost column); any other is one more than its deepest part. Each column to the right is
  built from the columns before it. `levels` only names the columns (`"Building blocks"`, …); a column
  with no name reads `Level N`.
- **Every component may have `properties`** — its primitive fields, even a building block's: `"name: type"`. They show as `name … type` rows on the card; a type too long for the row is cut
  there and shown whole in the Table view.
- **`contains`** names the parts by id. Each part is a row in the card under PARTS, joined by a line to
  the part's own card. Hovering a part row lights that one field, its line and the part it names (with
  what that part is made of); hovering a card lights its whole chain, down and up.
- **A building block can come from another chart**: `ref: "<that chart>"` draws it as a sub-chart
  (dashed, **Open ↗**) — any format — with its `flow dep add` link (SKILL.md §3).
- `kind` (the colour of the card's bar, named in the legend by `kinds`): `value`, `store`, `spec`, `driver`,
  `runtime`, `project`. `status`: `broken` (red dashed, **Breaks**) or `duplicate` (orange, **Twice** — a
  job done in two places). Leave it out when the part is fine.
- **A mark names its places: `where`.** Every `status` needs `where: ["path:line", …]` — each place it is
  about (the broken line; for Twice, every place doing the job), a project path from the project root or an
  http(s) URL. The **Breaks / Twice** badge links to the first place, the tooltip lists them all, and the
  Table view has a **Where** column. The check refuses a mark without `where`, a path that is no file, and a
  line past the file's end — a mark nobody can follow to its code is not a finding. Say WHY in `note`.
- Details are a `note` (hover, Table view) — cite `file:line` there.

Check, then write the HTML copy:

```bash
python3 -I <this skill>/templates/component_tree/check_component_tree.py "$D"
python3 -I <this skill>/templates/component_tree/export_html.py "$D"   # → $D/<name>.html
```

The Flowpad chart editor does not draw this format yet: it shows "needs a newer Flowpad". The HTML copy
is the chart — show it with `flow show file "$D/<name>.html"`. Open ↗ in the HTML goes to the sibling
chart's own HTML copy (`../<ref>/<ref>.html`), so write that one too.

Size: up to about 20 components (the check warns past it) and 8 properties per component — past that,
give a component a `ref` to its own chart.
