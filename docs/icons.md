---
id: 644cb4d9-bfd4-4a33-81d5-345c9f7cce04
---

# Icons

One principle, and everything else follows from it: **the backend names the
glyph, the frontend resolves the name.** A type, a provider or a data source
publishes a string; nothing in the UI decides which picture a thing gets.

That principle held long before this system existed — what was missing was
anywhere that said which names are legal. `TypeInfo.icon` stated the old
position outright: *"Free string by design: the set of valid lucide names lives
in the frontend's bundle, not here."* A misspelling was therefore invisible
until someone looked at a screen and saw the generic document glyph. The icon
registry is what closed that.

## Names are dot tags

An icon is named in the repo's one dot grammar — `flow_sdk/tags/grammar.py` and
its TS twin `ts_sdk/src/tags/grammar.ts`, the same grammar that serves bus tags
and the kind ontology. There is no second spelling.

```
brands.slack            a pack's icon
brands.claude.restore   a role — one more segment
lucide.rss              a declared family's member
Rss                     a bare legacy name; normalizes to a leaf tag
icons/my_type.svg       a path — a location, never a name
🎨                      not a tag at all; the value IS the glyph
```

**Collisions are not a concept.** Two packs may each declare `slack`; they are
`brands.slack` and `vendorx.slack`, and each is asked for by its full tag.
Nothing needs a precedence rule. A *bare* leaf (`slack`) is answered by whichever
pack has it first — arbitrary by definition, which is why a caller that cares
qualifies the tag.

**Resolution is best-match** — the deepest registered ancestor, which is exactly
`tag_ancestors`. `brands.claude.restore` resolves to itself when that role
exists and to `brands.claude` when it does not, because an icon is decoration
and a base glyph beats nothing.

That leniency has a cost, and the system pays it in one specific place: a
misspelled leaf on a valid path (`brands.slack.typo`) also degrades. So a
resolution reports the tag it ACTUALLY matched, and the fence test asserts
asked == matched. **Best-match at runtime, exact-match in CI** — graceful where
a person is looking, strict where a diff is.

## Packs

A pack is a namespace. It either carries artwork it enumerates, or *declares a
family* the renderer already has.

| Pack | Kind | Contents |
|---|---|---|
| `brands` | assets | 16 vendor marks |
| `flowpad` | assets | 13 of our own UI glyphs |
| `lucide` | bundle | declares the family; 105 files served |

They live at `flow_sdk/server/icons/<pack>/icon_pack.json` (+ `assets/`), are
served at `/icons` by the static mount in `flow_sdk/server/app.py`, and ship in
the wheel through the `server/icons/**/*` entry in `pyproject.toml`.

`lucide` lists **nothing**. Enumerating thousands of glyphs in a manifest would
be a second copy that drifts; instead the pack declares a `base` and the asset
is `<leaf>.svg` under it.

**A project or a person can own a pack too**: an `icon_pack` asset at
`agentic-assets/icon_pack/<name>/`, with the same manifest and SVG artwork only.
It is served at `/icon-packs/<kind>/`. Two checkouts of one project hold the same
pack (the same asset id): it counts once, and the copy whose manifest is newest is
served. Two different packs with one `kind` are an error on both. A pack whose
folder is gone leaves the list.

## The picker

One grid, `IconGrid` (`ui/src/components/ui/icon-picker.tsx`), is behind every
icon picker: tab, quick prompt, tag, agent, web app, and the icon of any asset or channel. It lists every pack
(`ts_sdk/src/icons/pickable.ts`): the user's and the project's own packs first,
then the common lucide icons, then the shipped packs; a search also covers every
other lucide icon. An icon is listed once per resolved tag, so `Slack`, which
lucide's old name and `brands.slack` both answer for, shows once.

What is saved is a lucide name (`Rocket`) or a full tag (`brands.slack`). Both
resolve through `resolveIcon`, so whatever stores an icon must accept both. A
`tintable: false` icon keeps its colours, so the colour swatches are off for it.

## A tab's icon and color

The look somebody gave a tab is one `Annotation` row on the thing the tab shows: `data.tab_color: true`, with `data.icon`
(and its `data.icon_color`) and `data.color`, the tab's own color. A row that says neither is deleted.

- **Two writers**: the pickers in the app (`ui/src/hooks/use-entity-notes.ts`), and `mark_tab` in the backend
  (`flow_sdk/builtin/tab_mark.py`), which Icon Builder also uses.
- **A session sets its own**: `flow tab icon <name>` and `flow tab color <color>`, `--none` to reset, no name to read (the
  `tab-mark` action). An icon or a color that does not exist is refused. The icon's own color is set only in the app.
- **The picker names the current icon** above its list, by the name the list has for it (`IconGrid`'s `unpicked`).
- The colors are the note colors; `tests/unit/test_tab_mark.py` keeps `TAB_COLORS` equal to `NOTE_COLOR_TOKENS`.

## The two shapes

`IconSpec` and `IconPackSpec` (`flow_sdk/schema/data_spec/icon_spec.py`) are
`DataSpec` subclasses, so `extra="forbid"` and `frozen` are inherited and a
misspelled manifest key is a load error.

| Field | Why it exists |
|---|---|
| `kind` | the leaf; the full tag is `<pack.kind>.<kind>` |
| `title` | what the picker shows, when the leaf does not say it (`gcp` → Google Cloud) |
| `asset` | path under the pack's `base` |
| `tintable` | **picks the render strategy** — see below |
| `color` | a brand's own colour, declared once instead of at every call site |
| `dark` | artwork for a dark ground; CSS selects it, no caller asks |
| `sub` | role → the TAG of a glyph to badge on |
| `aliases` | the vocabulary is genuinely two vocabularies |
| `source` | where the artwork came from |

**`tintable` is not decoration — it picks how an icon renders**, and it is what
makes icons work outside React. A tintable glyph is a CSS mask over
`background-color: currentColor`, so it inherits colour the way text does. A
four-colour brand mark cannot: it is an `<img>`, and an `<img>` has no way to
take the text colour around it.

**`aliases` exist because the codebase speaks two vocabularies.** `TypeInfo` says
`ClaudeCode`, the process tables say `claude`, the connection catalogue says
`anthropic` — all three in shipped data. Aliasing them is how one registry
answers for all three without a rename.

**`sub` composes instead of drawing.** `{"restore": "lucide.history"}` means
`<tag>.restore` draws the icon with a history badge on its corner. This replaced
four hand-made `*RestoreIcon` components that differed only in which mark sat
under the same arrow — and which no fifth vendor ever got for free.

`dark` is only meaningful when `tintable` is false: masking discards the
artwork's colour, so a tintable glyph already inverts with the theme and a dark
variant of one is a contradiction.

## Rendering

```tsx
<FlowIcon icon="brands.slack" className="h-4 w-4" />   // rendered
flowIconComponent('brands.slack')                       // a stored value
```

`flowIconComponent(tag)` is the load-bearing one: it matches `lucideByName`'s
signature and return type, which is why the app's module-scope icon tables
could keep their shape. A React hook cannot be called at module scope, so a
component VALUE — not a hook — is the unit the app actually consumes.

Props come from what the app measurably does. `className` passes through on
every strategy (the app sizes with `h-N w-N` across ~1,600 sites), `size` takes
a named step **or** a pixel number (`EntityIcon` derives one from its density),
`color` overrides the spec's, `badge` adds an ad-hoc sub-icon, `fallback` takes a
ReactNode for the cases a tag cannot express, and the rest spreads.

Sizing defaults are wrapped in `:where()` — **zero specificity**. The stylesheet
is injected at runtime and therefore lands last in the cascade; a plain
`.fp-icon{width:1em}` would beat `h-4 w-4` at every call site.

Outside React, `iconElement(tag, packs)` returns an `HTMLElement` and
`iconChip(tag, label, packs)` the labelled pill a stream inbox row wears. `useIcon` is
for callers that need the *resolution* — which pack answered, whether best-match
degraded — rather than a glyph.

## The bundle seam

`ts_sdk` depends on `dotenv` and nothing else; it cannot import `lucide-react`.
So the app registers its own lookup once, in `ui/src/lib/lucide-by-name.tsx`:

```ts
registerBundleRenderer((name) => lucideBySlug.get(name)); // keyed by kebab(export name)
```

Without it a `bundle` tag falls back to fetching its SVG, turning tree-shaken
inline geometry into one HTTP request per glyph.

## Validity, and why a new lucide name needs a command

**On the backend, a bundle name is valid only if its file is on disk.** The obvious alternative —
let the bundle vouch for every name its library might ship — makes `is_valid`
answer True for `nonexsitent` too, which is the one question the registry exists
to answer.

The app is wider: `resolveIcon` also accepts a name its registered bundle can
draw, so a person can pick any lucide icon. Such a glyph has no file, so it has no
`url`, and a page without the bundle draws nothing for it.

The served set is kept equal to the used set by
`scripts/build_lucide_icons.py`, which takes no hand-maintained list: it scans
what the codebase emits and cuts the artwork. `--check` is the CI form.

## Adding an icon

1. **A lucide name already served** — just publish it.
2. **A lucide name not yet served** — `uv run python scripts/build_lucide_icons.py`.
3. **New artwork** — drop the SVG under `flow_sdk/server/icons/<pack>/assets/`
   and add an `IconSpec` to that pack's `icon_pack.json`. Set `tintable: false`
   if it has colours of its own.
4. **A new pack** — a directory with an `icon_pack.json`. Nothing registers it;
   the registry globs.

Then run `pytest tests/unit/test_icon_spec.py`. The fence
(`test_every_emitted_name_resolves_exactly`) is what catches the drift this
system was built for — the same Drive source once shipped `GoogleDrive` on one
branch and `HardDrive` on three others.

## A thing with an icon of its own

An asset, a channel, an app or an agent can have its own icon instead of its type's. **Its own file says it**, so it travels
with the asset, and an older file is unchanged.

| Key | What |
|---|---|
| `icon` (an agent: `avatar`) | a lucide name, a full tag or an emoji; absent = the type's icon |
| `icon_pack` | the pack asset the icon comes from (`icon_pack-<id>`), only when Flowpad does not ship that pack |

- **Which types**: those whose `TypeInfo.icon_field` names the field. A new one declares it, puts `OwnIcon` on its entity and
  `OwnIconSpec` on its document; a parser without a document class reads both keys with `own_icon(header)`.
  `tests/unit/test_own_icon.py` fails until the type is listed there. A nano-app says it in its own manifest. MCP servers, and
  files with no place for a key (a spreadsheet, a session log), have none: their tab can.
- **One writer**: `set_icon` (`flow_sdk/icons/own.py`), behind the `icon-set` action and `setOwnIcon` in the SDK. It refuses what
  comes with Flowpad or a plugin, and says so when the file has a mistake that keeps it from being read.
- **One list draws it**: `/api/v1/assets/shown-types` gives every row with an own icon, and `use-shown-types.tsx` keeps it
  live. Draw a thing with `ShownEntityIcon` or `useThingIcon()` and pass its id (or path); `iconForType(type)` is for the type.
- **A project says it itself**, not in a file: its `icon` and `icon_color` are fields of the `Project`, shared with everyone in
  it through the hub like its language. The drawing is separate: a file in an icon pack, as for anything else, so somebody
  without that pack sees the default project icon. A shared project asks the hub first; a refusal is shown in the picker and
  changes nothing. A plain clone, or a project made from a template, starts with the default icon.
- **A colour too**: a type whose `TypeInfo.icon_color_field` names a field (only a project) gets the tab's picker, with its
  colours. `useThingIcon()` returns the icon in that colour. Draw a project with `ProjectIcon`, or `ProjectIconChip` with its
  name: a press on the icon opens the picker, one on the name does what the caller says.
- **A channel keeps its brand** as a small badge on the icon (`useSourceGlyphs`), so "Work WhatsApp" still reads as WhatsApp.
- **Where a person changes it**: the icon beside the name in the address bar, the big icon on a channel's or an app's page, and a
  project's chip and home (`EntityIconPicker`). An icon set on a tab still wins on that tab.
- **An icon that did not come along**: sharing an asset in a conversation brings the whole pack its icon is in
  ([asset exchange](snippets/asset-exchange.md)). When the pack is missing, the thing shows its type's icon, and the
  conversation it came from (and its picker) offers to ask for the icons or install them.
- A Flowpad older than this refuses an automation, a wizard or an app whose file has `icon_pack` (their files take no unknown
  key), and an automation or a wizard with `icon`.

## An icon somebody makes

The wand beside a picker's search (`ui/src/components/icons/MakeIconButton.tsx`, a [Vibe button](modes/vibe_mode.md)) opens a
chat with **Icon Builder**, an agent that comes with Flowpad (`flow_sdk/system_projects/flowpad_assistant/agentic-assets/agent/icon-builder/`),
and its page beside it: `/dock/icon-builder?for=<TypeId>[&tab=1]`, without `for` when the icon is for nothing in particular. Icon
Builder is also among a project's agents (`listed` in its `agent.json`). Asking any other chat for an icon opens the same page.

- **The agent draws, the page does the rest.** The agent hands its icons over with `flow icons draft <file.svg>…` (`--icon <tag>`
  for one Flowpad has, `--for <TypeId> [--tab]` when the page does not know yet); its job is the `icon-maker` skill. The page
  (`ui/src/components/icons/IconBuilderPage.tsx`) shows them, the chosen one at the size of every place that will draw it, and
  where it will be saved. It saves, takes back and downloads by itself, and then says in the chat what it did.
- **Kept on the chat**: `context_data["icon_drafts"]` (`IconDraftsSpec`), written by `flow_sdk/icons/drafts.py`. Icons are only
  added, so number 3 stays number 3; icons for another thing start a new page.
- **An icon Flowpad has is set, not copied** (`brands.slack`): there is nothing to save. A brand it does not have is drawn in its
  own colours.
- **A drawing is only ever an image** (a mask, or an `<img>`), never part of the page, and is checked before it is kept.
- **Download**, made in the browser (`icon-files.ts`): SVG; PNG and JPG at 512 × 512, a one-colour icon in black; IconSpec, a
  `.zip` with a pack of this one icon that works unzipped in any project's `agentic-assets/icon_pack/`.
- **Undo** puts back what was there before and deletes the new file, for the last save.

**Where it is saved follows what it is for** (`icon_places`, the default first). Nothing is written before the Save button.

| The icon of | Saved in | Or, if they choose it |
|---|---|---|
| a tab | **My icons**: `<user assets>/agentic-assets/icon_pack/my-icons-<machine>/` | the pack of the project the thing is in |
| a quick prompt | My icons | the pack of the project it is kept in, if any |
| a project, or an agent, a web app, a channel or any other asset in one | that project's pack: `<project>/agentic-assets/icon_pack/<project>-icons/` | My icons |
| a tag, a personal channel, or anything in no project | My icons | |

A personal pack has six letters of the machine's id in its name, so two people's icons never answer for one tag. Its `title`
("Dana's icons") is what others see.

- `save_icon` checks the drawing (`svg_text_problems`), adds it to the pack (creating the pack; a name in use gets a number,
  never an overwrite), indexes it, and sets it: the type's `TypeInfo.icon_field`, the quick prompt's annotation, or the
  tab's mark.
- A folder that cannot be written refuses the save in words ("The acme folder is read-only."), and leaves nothing behind.
- **It draws at once in every open window**: a pack's index event makes the app fetch the packs again (`ts_sdk/src/main.ts`). A
  pack that arrives with a whole project's index, which sends no event per pack, shows after a reload.
- A project's icon is a new file in the project, left uncommitted. Whoever does not have the pack (a teammate before it is
  committed, the hub) sees the thing's normal fallback.
- No button on the hub (no session can run there), and none that works while a tag has unsaved edits: the chat leaves the page.

## What is deliberately NOT in the icon system

- **Static `lucide-react` imports.** 417 files do `import { Check }` and render
  `<Check/>`. That is not a competing resolver — there is nothing to resolve —
  and trading a compile-checked symbol for an unchecked string is a downgrade.
- **`iconForType(type)`** stays as the type→name adapter. CLAUDE.md's
  non-negotiable type-icon rule names it, and it is three lines over the seam.
- **`sourceIcon`** is a name-SELECTION rule (a channel glyph beats the spec's
  default), not a resolver. It ends in the registry.
- **`IconWithBadge`** composes two arbitrary components; `FlowIcon` composes
  tags. Different tools.
- **`FusionSpinner`** is an animation with four hand-drawn frames and its own
  size API, not an icon.

## Seeing it

`examples/icon-gallery/` renders every pack through `FlowIcon` against the app's
own theme tokens — sizes, colours, sub-icons, chips, the collision cases and the
no-React path side by side.

```bash
uv run -m flow_sdk.server.run
cd ui && npx vite --config vite.icon-gallery.config.ts
```
