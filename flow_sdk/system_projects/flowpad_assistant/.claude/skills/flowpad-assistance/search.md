# Action: search

Search local files, skills, agents, specs, plans, tasks, markdown docs, claude sessions, and any other indexed records via SQLite FTS5. Use this whenever the user asks to **find**, **look up**, **search for**, or **show me X** without giving an explicit TypeId.

This is a read-only discovery action — it never writes to disk, never mutates the DB. Compose it with the `flowpad-navigation` skill to open whatever the user picks.

## How to search

```bash
flow record search "<query>" [<time>] [<limit>] [--type <record_type>]
```

Only the query is required.

| Arg | Meaning |
| --- | --- |
| `query` | Search text; every word must match. FTS5 syntax allowed: `task`, `release notes`, `plan AND auth`, `kwa*`. Quote phrases. |
| `time`  | How far back `modified_at` may be: `all` (default), `1m` (a month), or a number and `h`, `d`, `w` or `y` — `12h`, `90d`, `1y`. |
| `limit` | Max results (>= 1), default 20. |
| `--type` | Only this `record_type`, or a comma list: `agent`, `skill`, `task`, `markdown`, `agentic_process` (a session) … |

## Output

Success — exit 0, single JSON line:

```json
{
  "ok": true,
  "query": "release notes",
  "time": "1w",
  "limit": 10,
  "indexer_ready": true,
  "total": 3,
  "results": [
    {
      "record_id": "...",
      "record_type": "task",
      "name": "Write release notes",
      "snippet": "…<mark>release</mark> notes…",
      "status": "to_do",
      "scope": "",
      "asset_ref": "/abs/path/to/source/file",
      "created_at": "...",
      "modified_at": "..."
    }
  ]
}
```

`record_type` + `record_id` together form the TypeId (`<record_type>-<record_id>`) — pass that to the `flowpad-navigation` skill to open one.

`snippet` is FTS-highlighted with `<mark>…</mark>` around matched terms. Strip the markers when echoing back to the user.

`asset_ref` is the underlying source file (manifest.json, .md, .jsonl, …). Read it directly with the `Read` tool when the user asks for the contents of a hit, instead of fetching through more CLI calls.

## Exit codes

| Exit | Meaning |
| ---- | ------- |
| `0`  | OK — JSON on stdout. |
| `2`  | Bad arguments (empty query, unknown `time` value, `limit < 1`). |
| `5`  | Cannot reach the Flowpad server. |
| `7`  | The search did not run (`SEARCH_FAILED`) — not the same as nothing found. |

## Patterns

### "Find X and open it"

1. `flow record search "<X>" all 5` (add `--type` when the user names one: "the X agent")
2. If `total == 0`, tell the user nothing matched. Stop.
3. If `total == 1`, treat it as the answer.
4. If `total > 1`, pick the best match by name/recency and tell the user *"found N — opening the most recent: <name>"* before opening it.
5. Pass `<record_type>-<record_id>` to `flow show entity`. See the `flowpad-navigation` skill.

### "What did I work on today / this week?"

Search needs a word. With none, list each type the user means, newest first, with the call below and
`filter={"match":{},"order_by":{"updated_date":"desc"},"limit":20}`, then keep the rows inside the time they asked for.

### Listing entities by an exact field value (e.g. "running processes")

FTS search above is text-only — it can't answer *"list the agentic_processes whose `status` is `running`"*. When you need an **exact field match** on a typed list, query the graph API for that type and let the indexer's stored fields do the matching. **Do not hand-build a `key:value` filter string** — the backend parses `filter` with `json.loads`, so the param MUST be a JSON object:

```bash
# Correct — filter is a JSON object, URL-encoded:
flow record search   # ← preferred whenever a text query suffices; only drop to the API for exact field lists.

# When you genuinely need an exact field list, the graph GET's filter is JSON, with paging inside it:
curl -sG -H "X-Cookie-Gate: $(flow auth get-cookie-gate)" "http://127.0.0.1:$PORT/api/v1/graph/agentic_process" \
  --data-urlencode 'filter={"match":{"status":"running"},"limit":10}'
```

| | `filter` value | Result |
| --- | --- | --- |
| ✅ Correct | `{"match":{"status":"running"}}` | matches `status == "running"` |
| ❌ Wrong | `status:running` | **500** — `Invalid query filter JSON: Expecting value: line 1 column 1` |

`--data-urlencode` is what keeps the JSON braces/quotes intact on the wire. Resolve `$PORT` from your instance's `server.json` (or `flow context`); never hardcode it. This is the one read-only exception to *"never call backend APIs directly"* — it mutates nothing.

### Disambiguating

When several rows have the same `name` (common for things named after files, e.g. `electron.md`), use `asset_ref` to disambiguate to the user. Don't open one without confirmation when the user's phrasing is ambiguous.

## When to stop

After printing the result list (or opening the chosen item), stop. Don't run extra `flow record search` calls to "verify" — the FTS table is the source of truth, and a second query against the same window will return the same rows.