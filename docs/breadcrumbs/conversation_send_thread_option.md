---
id: 83fe7538-68aa-49d7-b5a4-c1154a719f40
---
# `flow conversation send`: `--reply-to` quotes, `--thread` opens/joins a thread

## Rule
In `flow_sdk/cli/commands/conversation_cmd.py::send_message`:
- `--reply-to <message-id>` sets `reply_to_id`, which quotes the message and stays in its thread if already in one, without opening a new native thread (matching commit `35d187603`).
- `--thread <message-id>` sets `thread_root_id`, which opens or joins the native thread rooted at that message.

## Guarded by
- `tests/cli/test_conversation_cmd.py::test_send_reply_to_threads_and_show_reads_one_thread`
