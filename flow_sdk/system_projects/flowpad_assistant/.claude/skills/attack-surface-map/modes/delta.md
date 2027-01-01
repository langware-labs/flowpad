# delta <base-commit> — what changed since the last map

The cheapest high-yield pass there is: a new mechanism nobody mapped is where new holes live.
On one product it found a critical ownership hole in a single afternoon.

1. **Base.** Use the arg, else `baseline:` in `.pentest/profile.md`. Show
   `git log --oneline <base>..HEAD | wc -l` and the date range, so the reader knows the window.
2. **Inventory with `--base`.** `+` rows are new doors, `~` rows are doors whose handler changed.
3. **Security-relevant diff, by path.** `git diff --stat <base>..HEAD` over: auth and policy code,
   the policy file(s), credential models, socket handlers, anything the profile marks sensitive.
   Read every hunk in the policy file(s): a role gaining an action, a forbid list changing, a new
   exception, a new role.
4. **New mechanisms.** From `git log <base>..HEAD --format='%h %s'` and new files, list mechanisms
   that did not exist at the base: a new kind of principal or key, a new shared layer, a new
   credential the service mints, a new way onto a machine, a new third party. Each one is a global
   gap until the map has a section for it.
5. **Classify.**
   - **Local gap**: a door or claim the map (or security doc) already covers whose code changed.
     State what the doc says and what the code now does, with `file:line`.
   - **Global gap**: a mechanism with no section. Rank by what an attacker gains if it is weak
     (code on someone's machine > credentials > cross-tenant data > spend > disclosure).
6. **Stale claims.** grep the security doc for words that rot: "only", "today", "uncommitted",
   "in memory", "single process", "no … reaches". Check each against the code.

Output: a chat report, verdict first, with two tables (local gaps; global gaps ranked) and the
leads in the lead schema appended to `.pentest/surface.json`. Do not rewrite the doc here; say
which sections need it.
