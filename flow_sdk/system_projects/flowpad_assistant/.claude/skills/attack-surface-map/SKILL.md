---
id: 73f62f45-1e9b-48e5-9622-fa4996ecf31a
name: attack-surface-map
description: >-
  Maps a service's attack surface from its code: every entry point a caller can
  reach (REST routes, action registries, WebSocket messages, webhooks, CLI,
  jobs and schedulers, queues and RPC, outbound egress), every kind of principal
  and where its credential lives, and the trust boundaries between them. Writes
  the map into the repo's `.pentest/` folder and keeps it honest: `delta <commit>`
  lists what changed since a baseline (local gaps: covered but changed; global
  gaps: new and uncovered), `check <doc>` tests a security doc's claims against
  the code. Use for "map the attack surface", "what can a caller reach", "what
  changed security-wise since X", "is the security doc still true", before a
  pentest or a threat model, or to review a PR's new entry points. Stands alone;
  the `pentest` skill and its area commands consume its output. NOT for proving
  holes (pentest), fixing them, or scanning for secrets (cred-scan).
tags: ''
version: 1
---

# Attack-surface map

A map is a list of doors, who may knock, and what they carry. It is read by people and by the
`pentest` skills, so it must be complete before it is clever: a door missing from the map is a door
nobody tests.

The map claims nothing is safe. It names what exists, where, and who reaches it; every "this looks
weak" goes out as a **lead**, never a finding.

## Modes (from the skill arg)

| Arg | Load | Does |
|---|---|---|
| *(none)* / `map` | `modes/map.md` | Full map: inventory → principals → boundaries → leads. Writes `.pentest/surface.json` and `.pentest/surface.md` |
| `delta <base-commit>` | `modes/delta.md` | What changed since a baseline: local gaps and global gaps, ranked by risk |
| `check <doc>` | `modes/check.md` | Each claim the doc makes about an interface, against the code today: holds, stale, or wrong |

## Before any mode

1. Read `.pentest/profile.md` at the repo root if it exists: it names the service roots, the
   project's registry decorators, the principal list, the security docs and the last baseline.
   No profile → ask for the service root(s), then create a minimal profile from what you learn
   (template: `../pentest/references/profile-template.md`).
2. Read `.pentest/learnings.md` if it exists: product-specific traps beat generic advice.
3. Never edit product code, policies or security docs here. Output goes to `.pentest/` only.

## The inventory script

`scripts/inventory.py` (this skill) lists every decorated handler by AST, with no import or run:

```bash
python3 <this skill>/scripts/inventory.py --root <repo> --include '<pkg>/**/*.py' \
  --decorator <registry-decorator> [--name-keyword <kw>] --doc <security-doc> [--base <commit>] --json .pentest/surface.inventory.json
```

Flags per line: `!` not named in any `--doc` (text match: a lead, not proof of a gap), `+` added
since `--base`, `~` its handler body changed since `--base`. Python services only; for any other
stack, or for entries the AST cannot see (a router built from a table, a message dispatcher keyed
by string), and for any non-decorator framework, list them by reading the dispatch code, and say in the map which part was read by hand.

The script finds handlers. It does not find:
- **WebSocket message types** dispatched inside one socket handler: read the dispatcher.
- **Inbound channels that are not HTTP**: mail intake, queue consumers, pub/sub and RPC between
  processes, schedulers firing callbacks, file watchers.
- **Egress**: every place the service calls out with a caller-influenced URL, host or path.
Each of those is its own row in the map, found by grep plus reading.

`check` is the security cut of `docit` (docs vs code): it rates claims, it never rewrites the doc.

(This skill ships with Flowpad in the `flowpad_assistant` system project. `<this skill>` is this
folder.)
