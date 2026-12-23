---
id: 34d4fd67-feb4-43d9-ab38-f31d18c59188
title: Per-item work stays off the event loop
tags:
- breadcrumb.test.loop_item_work.rules
description: Work done once per transcript line, response field or scanned file must
  run in C or in a thread, never in Python on the server's asyncio loop - parse and
  encode sessions in a thread, encode plain data with json.dumps, resolve no path
  twice. The tests count the work on the loop's thread, never seconds.
---
# Per-item work stays off the event loop

> Ground truth. Proven on 2026-12-22 (FLOWPAD-2438): py-spy recordings of the Q box showed the work on the loop, and each test fails on the old code and passes on the fix. Do not edit without the user's approval.

```test_debug
tag: breadcrumb.test.loop_item_work.rules
sites:
  - rel_path: tests/api/test_transcript_route_loop_work.py
    line: 84
    note: "FAILING? read this tag's rules first; parse and encode a session in a thread"
  - rel_path: tests/api/test_api_response_plain_data.py
    line: 60
    note: "FAILING? read this tag's rules first; encode plain data with json.dumps, not jsonable_encoder"
  - rel_path: tests/api/test_api_response_plain_data.py
    line: 83
    note: "FAILING? read this tag's rules first; encode plain data with json.dumps, not jsonable_encoder"
  - rel_path: tests/unit/test_fs_store/test_auto_index_loop_resolves.py
    line: 62
    note: "FAILING? read this tag's rules first; keep the path the scan resolved, resolve stored rows in a thread"
proven: 2026-12-22 · FLOWPAD-2438
statements:
  - text: A transcript route parses, serializes and encodes the session in a thread.
    about:
      - flow_sdk/server/routes/transcripts.py:197
      - flow_sdk/server/routes/transcripts.py:319
      - flow_sdk/server/routes/transcripts.py:118
  - text: An API response that is already plain JSON is encoded by json.dumps, not walked by jsonable_encoder.
    about:
      - flow_sdk/server/routes/graph.py:445
  - text: A payload with a key JSON cannot hold, or a _sa key, still takes the full jsonable_encoder walk.
    about:
      - flow_sdk/server/routes/graph.py:445
  - text: A path the scan child resolved is never resolved again when its line is decoded.
    about:
      - flow_sdk/fs_store/indexer/ndjson_stream.py:109
      - flow_sdk/fs_store/fs_ref/base.py:23
  - text: An auto-index resolves only the stored rows the run can change, and does it in a thread.
    about:
      - flow_sdk/fs_store/indexer/index_function.py:395
```

## Expected behavior

The Flowpad server answers every request on one asyncio loop. Reading a long session, returning a big list or selecting a big project may take time, but the loop stays free meanwhile: the Python work done on its thread does not grow with the lines, fields or files involved.

## Internals

1. **Transcript routes** - `get_transcript` (`flow_sdk/server/routes/transcripts.py:197`) and `get_worker_session_transcript` (`flow_sdk/server/routes/transcripts.py:319`) build `AgentTranscriptFile` and `_assembled_entries` with `asyncio.to_thread`. `_encode_transcript` (`flow_sdk/server/routes/transcripts.py:118`) runs in a thread too and encodes one entry at a time: a single `json.dumps` of the whole session holds the GIL throughout, which freezes the loop from another thread just the same.
2. **API responses** - `ApiJSONResponse.encode_text` (`flow_sdk/server/routes/graph.py:445`) lets `json.dumps` walk the data in C and calls `jsonable_encoder` only for a value it cannot write (a model, a date). FastAPI's own path calls the encoder several times per field.
3. **Auto-index** - the scan runs in a child process that already resolved each path. `ResolvedPath` (`flow_sdk/fs_store/fs_ref/base.py:23`) tells `FSRef` to keep it. `OwnerPreload.stored_occurrences` (`flow_sdk/fs_store/indexer/index_function.py:395`) resolves the paths of stored rows, so the run passes it only the rows it walked, inside `asyncio.to_thread`. The owner lookup reuses the path the probe thread resolved. A resolve costs a disk call per folder in the path.

| Work on the loop | Old | New |
| --- | --- | --- |
| Transcript, 200 lines: lines parsed / entries serialized / values encoded | 200 / 200 / 12,433 | 0 / 0 / 0 |
| Git status, 64,317 files: encoder calls | 707,508 | 1 |
| Auto-index, 30 files: paths resolved | 42 (old decoding), 39 (old preload) | 9, none of them a scanned file |

## Invariants

- **The body does not change.** Clients get the bytes the full walk produced; the plain-data tests compare them. A faster encoder that changes a date, an enum or a key is wrong.
- **A thread is not enough for one long C call.** It keeps the GIL, so split the work into pieces that return to Python in between.
- **Only a path resolved by this code is a `ResolvedPath`.** Wrapping a raw user path skips the resolve it needs, and two spellings of one file then count as two files.
- **Counted, never timed.** The tests count calls on the loop's own thread; wall time is flaky on loaded machines.

## Failure modes

- **`lines parsed` or `entries serialized` is not 0**: a transcript route reads the session outside `asyncio.to_thread`.
- **`values encoded` or the encoder calls grow with the rows**: the route returns a model FastAPI encodes itself, or `encode_text` fell back to the full walk. Look for a non-JSON key or a `_sa` key in the payload.
- **`of_docs` is not empty in the auto-index test**: a `Path.resolve` per scanned file came back, in the decoding, the stored rows or the owner lookup.
- **The auto-index test times out**: it needs `--long`, and a cold start on a loaded machine can pass the 30 s cap. Do not raise the cap; run it again on a quieter machine.
