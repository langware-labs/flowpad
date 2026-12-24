---
id: f3e65f37-014f-44a4-83ee-32fd444deafd
---
# Plugins: a project that ships one

A **plugin** is a set of skills, commands, subagents, MCP servers and hooks that people install into their own
agent. A Flowpad project is where one is made; the plugin is what the project ships. The type is `agent_plugin`
(`flow_sdk/builtin/agent_plugin.py`). The older type `plugin` is something else: a Claude Code plugin **installed**
on this computer.

## What makes a project have one

A `plugin.json`, the shared Agent Plugins manifest: at the project's root, or `plugins/<folder>/plugin.json` when the
project has several. Flowpad keeps its own data (id, which parts go in, which agents it is made for, where it goes) in
`extensions["ai.flowpad"]` of that file, and a release leaves that block out. A plugin made elsewhere has no such
block: its parts are what the standard folders hold.

Parts stay where they are in the project (`.claude/skills`, `.mcp.json`, …). The row holds a name and a place only;
everything on the page is read from the files and from git each time, so nothing can be out of date. Writes change the
JSON in place, and keys Flowpad does not know survive.

## From files to a release

| Module of `flow_sdk/plugins/` | Answers |
| --- | --- |
| `parts.py` | what the project has that can go in, and what goes in |
| `rules.py` | which kind of part reaches which agent, and why not: the ONE table behind the page, the build, the checks and the install page |
| `build.py` | the release's files, from the project. Pure: writes nothing |
| `checks.py`, `fixes.py` | what stops a release or makes one place refuse it; what Flowpad puts right by itself, and Undo |
| `cases.py` | test cases (`evals/`, the format `claude plugin eval` reads), run with the plugin and without it, only when asked |
| `version.py`, `history.py` | the next version and its draft notes, with no model; what was released, read from git |
| `release.py`, `places.py`, `ledger.py` | the steps of a release; where it goes; what only this computer knows about them |
| `package.py`, `session.py` | a released plugin in another project; a plugin inside one session |

A release is a commit on a branch of its own and an annotated tag on it:

| | Branch | Tag |
| --- | --- | --- |
| Plugin at the root | `release` | `v1.4.0` |
| Plugin in `plugins/<folder>/` | `release-<folder>` | `<folder>--v1.4.0` |

```
plugin.json  mcp.json  skills/     the shared standard
claude/  codex/  copilot/          each a whole plugin in that agent's own words
README.md  LICENSE  CHANGELOG.md
```

One folder per agent, because they read the same file differently: Codex takes a server's key only as the name of a
variable, Copilot only from its own file, Claude asks the person for it. The files that make the install commands work
(`.claude-plugin/`, `.agents/plugins/`, `.github/plugin/marketplace.json`) are on the default branch and point at the
release branch; other entries in them are kept.

**What Release does to the project's git.** It commits the plugin's own files on the branch the project is on and
pushes that branch, then writes the release branch and the tag through a temporary index. It never switches branches,
and it does not touch the person's index or other changed files.

**A release that stops** (a lost network, a restart) shows as stopped. Each step is saved as it ends and first asks
whether it is already done, so Try again goes on from there and nothing is tagged twice. Nothing is replayed by itself.

**Withdraw** releases the version before it again, as the next version: a version people already have is never changed.

## Where it goes

GitHub and Flowpad by default; the Claude and Codex directories when the person chooses them. No directory can be
asked for a plugin's status, so the person marks it: Live, or Not accepted with the reason. The Codex directory takes
an uploaded ZIP, without hooks.

On Flowpad a plugin is a published asset of a shared project, with a page anyone who can read the project opens, on
the hub and the desktop. The hub counts the signed-in people who have it in a project, and only says
how many.

## A plugin in another project

Install adds a dependency on the release branch (`git+<repository>#release`), so the project gets what everyone gets
and nothing of the maker's project. A checkout of a release and a checkout of the project it is made in never stand in
for each other, also on the maker's own computer.

- A key it asks for becomes a credential of the project that uses it, and leaves with it.
- What starts by itself (a hook, a server that runs on this computer) is off until the person turns it on here. An
  update that adds one asks again.
- Every session in that project has it, as a private copy in the process's record: nothing is installed in the agent.
  Claude Code and Copilot load it as a plugin; OpenCode reads its skills; Codex loads only installed plugins, so its
  skills are told to it and its servers set for the run.

"Try it" is the same path with the files as they are now, in an empty folder of its own.

## Tests

`tests/unit/test_plugins/`, and in a browser `ui/tests/e2e/plugin/` (see `ui/tests/e2e/RUN.md`).
