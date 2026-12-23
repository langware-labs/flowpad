# map — the full attack surface

Four passes, in order. Each writes its section of `.pentest/surface.md`; the inventory also goes
to `.pentest/surface.json` (the `pentest` skills read the JSON).

## 1. Doors (inventory)

Run `scripts/inventory.py` over every service root the profile names, with the project's
registry decorators. Then add by hand what the AST cannot see (SKILL.md lists it). Every door
gets one row:

| field | meaning |
|---|---|
| `id` | stable: `<kind>:<method>:<path-or-name>` |
| `kind` | route, websocket, ws-message, registry, webhook, inbound-channel, job, rpc, egress |
| `where` | `file:line` of the handler |
| `reach` | anonymous / any signed-in / role-gated / credential-type-gated / internal-only |
| `flags` | declared exceptions on the door (public, human-only, verified-by-driver, …) |
| `state` | does it change state? a state-changing GET is a lead (CSRF, link prefetch) |

Group doors by area (auth, sharing, compute, money, messaging, files, admin…) so a reader can
find their part fast.

## 2. Principals and credentials

List every kind of caller the service recognises. For each:

- **how it authenticates** (session cookie, JWT, API key, signed URL, header key, webhook
  signature, machine enrollment, anonymous marker);
- **every shape of its credential** (scoped, bound to a target, bound to a machine, per-role,
  per-generation, delegated) and **where each copy lives** (browser, the user's machine, a
  sandbox a stranger uses, a third party, a log, a URL);
- **its lifecycle**: who mints, rotates, revokes; what expiry, transfer and delete do to it;
- **the boundary it is held to** (the role walk it starts, the actions it is floored from).

Where a credential lives matters more than whose it is: a key on a box a stranger uses is that
stranger's key.

## 3. Boundaries

Draw the lines the service promises: tenant from tenant, person from person, a sandbox from the
service, a person's own machine from everyone else, a visitor from the owner, the service from the
third parties it calls with its own credentials. For each line, name the code that holds it
(`file:function`). A promise with no code behind it is a lead.

Include shared infrastructure between processes (a cache, a queue, a pub/sub bus): who may
write to it, and whether what it carries is authenticated.

## 4. Leads

While mapping, write down every place that looks weak, in the lead schema
(`../pentest/references/lead-schema.md`). The themes catalogue
(`../pentest/references/themes.md`) lists the shapes that produced most past holes; walk it
against the map once, deliberately. A lead names the door, the principal that would need to
reach it, and the secure behaviour a test would assert.

## Output

- `.pentest/surface.md`: doors by area, principals table, boundaries, leads. Header: the commit
  mapped and today's date.
- `.pentest/surface.json`: `{commit, date, doors[], principals[], boundaries[], leads[]}`.
- Set `baseline: <commit>` in `.pentest/profile.md`, so the next `delta` knows where to start.
- Report in chat: counts per area, the five leads that matter most, what was read by hand
  rather than scanned, and what was not covered.
