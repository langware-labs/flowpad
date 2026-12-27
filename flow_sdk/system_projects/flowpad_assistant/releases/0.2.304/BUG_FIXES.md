---
release: 0.2.304
from: v0.2.303
to: HEAD
source_hash: c025cc5928854394
---

# Flowpad 0.2.304 — bug fixes

## Data lost, duplicated, changed or sent

- **Assets / a file with a mistake** — saving one field of an asset whose file could not be read (a typo in its JSON) replaced the whole file with that field, and what its author had typed was lost. Fixed: nothing is saved, and it says the file has a mistake to fix first. (`236ae1e4d`)
- **Received assets / Remove** — removing an asset that came in a message deleted every file it had brought, also the identical ones that were in the project before it. Fixed: files that were here first are kept. (`7d454b2db`)
- **Received assets / started by themselves** — something shared into a conversation of a project was installed and set up at once, also what Flowpad itself runs (a channel, a data source). Fixed: nothing is started, and what would run waits for your own Install. (`7d454b2db`)
- **Sharing a data source** — the shared data source carried its owner's account, addresses, private settings and reading position to the other person. Fixed: only what its own file holds is sent, and such fields are refused when they arrive from an older Flowpad. (`7d454b2db`)
- **Shared projects / empty skills** — a skill published in a shared project was written as an empty file on the other members' machines, and passed for the real skill. Fixed: no file is written until the project's repository brings the real one. (`980603702`)
- **Contacts / one person, several contacts** — each roster, message and account was matched to a contact by its own rule, so one person was kept in several contacts (a help desk sender beside the contact with the same Flowpad account), each with its own name, trust and block. Fixed: one rule says who an address is, and existing duplicates are joined once at the first start; accounts and trust are kept, and a block wins over trust. Two that share only a phone number and that you judged differently are left apart. (`3fb172eff`)
- **Contacts / learned twice at once** — a person without an email who was learned from two places at the same moment was stored as two contacts. Fixed: one contact. (`38a826bdb`)
- **Contacts / your own accounts** — the accounts you connected yourself were shown as strangers, marked "untrusted". Fixed: they are on your own card and shown as you. (`3fb172eff`, `38a826bdb`)
- **Your name** — some screens showed the name of your account instead of the one you typed for yourself. Fixed: every screen shows the one you typed. (`880353c4b`)
- **Team conversations / author** — each read of a help desk's team conversation put `flow_conversation:` in front of the author's id once more, so the author was wrong, and every message was saved and announced again each time. Fixed: the author is kept, and messages already damaged are repaired when they are read. (`66598d476`)
- **Tags / definition erased** — creating a tag, or saving a tag's card, when that tag was already defined replaced its definition: the description, colour and icon were lost. Fixed: an existing definition is kept, and only the fields you change are written. (`0cdd017bd`)
- **Tags / wrong tag removed** — taking a tag off a message moved the next tag's remove button under the pointer, so a quick second click removed that one too. Fixed: each tag keeps its own button. (`05750a148`)
- **Statements** — an agent could mark its own sentence as stated by you, and did so for texts you had only approved in a plan. Fixed: what an agent writes is proposed, and `flow tag put` refuses to mark a statement as stated. (`1a71ef06c`)
- **Built-in agents and skills** — on a computer that also has Flowpad's source code open as a project, or that once ran from it, Flowpad's agents used the source folder's copy of the built-in skills, edits in progress included. Fixed: the running Flowpad uses its own copy. (`8ca84164c`)

## Messages, channels and calls

- **Help desk / no answers** — after one refused sign-in (the hub restarted, or the login lapsed) the desk agent's source on a staff member's computer stayed stopped after the next sign-in, and customers got no answer. Fixed: a sign-in starts every source of the desk again, yours and the agent's. (`3e7280c78`, `50adb14bf`)
- **Agents / slow after a refused sign-in** — a source that was stopped at the moment its agent started went on being read at the slow pace after it was well again. Fixed: it gets the agent's own pace back. (`21cfd7826`)
- **Slack through Claude / late replies** — replies were looked for only under the channel's newest 100 messages, so on a day with more than that a reply under an older message was never read while the channel said it was well. The first read could also run into its two minute limit, and the start time could be hours off. Fixed: replies are found by Slack's own search, and the time is given exactly. (`ac1955f08`)
- **Channels read in a browser / screen off** — with the screen off, pages such as Telegram Web stayed blank, and the channel read nothing all night. Fixed: it goes on reading. (`10a4f4a18`)
- **Channels read in a browser / lost tab** — when the browser unloaded the channel's tab for lack of memory, or the tab crashed, every later read failed and left an empty tab behind, and the channel never recovered by itself. Fixed: such tabs are not unloaded, and one without a page is loaded again. (`9fd04716a`)
- **GitHub / search limit** — one read used eight searches of the 30 a minute that GitHub allows a person, so a few reads in a row, or a second Flowpad, hit the limit. Fixed: four searches a read. (`c1255a401`)
- **Installed channels** — a channel you installed from a conversation was not offered under "Add a channel" until something used it, and again after each restart. A removed one went on running, and could not be installed again properly. Fixed: all three. (`980603702`)
- **Installed channels / keys** — a channel added for yourself did not find the key saved in the project its channel type is installed in. Fixed: it reads it from there. (`980603702`)
- **Installed channels / crash** — a channel whose code exits when it is loaded ended Flowpad's own process. Fixed: it is shown as a channel that did not load. (`980603702`)
- **Removed skills** — removing a received skill left compiled files behind in its folder. Fixed: they go too. (`980603702`)
- **New data sources** — a source just connected, such as a calendar, stayed empty for up to a minute unless somebody pressed sync. Fixed: it is read at once. (`954c280fd`)
- **Data source setup** — the setup window said that every source needs one thing "before it can bring messages in", also a calendar. Fixed: it says "before it can start". (`ea4b27e20`)
- **Calendar / called-off meetings** — answering a Google Calendar meeting that was called off said "You are not invited to this meeting". Fixed: it says the meeting was called off. (`139154957`)
- **Calls / ended** — a conversation page left open did not show that its call had ended. Fixed: it is told. (`103af803c`)
- **Voice / OpenAI credit** — an OpenAI account out of credit was reported as a rate limit that the next try would pass. Fixed: it says that credit must be added. (`a25e14682`)
- **Conversation apps** — choosing an app a conversation cannot be shown through broke the request instead of saying why. Fixed: it is refused with the reason. (`2e29498a9`)
- **Publishing / false alarm** — installing an asset that nobody had published raised a cloud error. Fixed: it only says that it is not published. (`236ae1e4d`)
- **Stream Inbox in the cloud** — a conversation you had read was shown as unread again. Fixed: it stays read. (`21cfd7826`)
- **Tags / newsletters under the wrong tag** — a tag with no description was never offered to the classifier, so a message that fitted it got the tag above it, "100% sure", and no screen said why. Fixed: it is offered by its name, and its page warns until a description is written. (`d2a532cc0`)

## Sessions, terminals and workers

- **Codex / prompt not sent** — a prompt Flowpad sent to an idle Codex could stay in its input box while the queue called it delivered; Copilot was written to in the same way. Fixed: it is sent. (`64b00a178`, `fd7ab2f06`)
- **Claude / wrong `flow` command** — on a busy computer an agent could run the installed Flowpad's `flow` instead of the one of the Flowpad it belongs to, and commands failed (it could not end a call). Fixed: it always runs its own. (`b6fc120a3`)
- **Terminals / not attached again** — about 1 in 50 times, a terminal stayed dead after "Trust folder" started Claude again. Fixed: it attaches. (`51015917a`)
- **Needs you / idle teammates** — a session whose teammates had nothing left to do stayed on "Working in background", did not appear in "Needs you", and closing its tab asked first. Fixed: it is done. (`49bf1282c`)
- **Needs you / OpenCode** — a finished OpenCode chat came back to "Needs you" after every restart. Fixed: it does not. (`f2c7063a9`)
- **Vibe / chat without a project** — nothing could be typed in an existing chat that had no project. Fixed: it can. (`78d757073`)
- **`flow process open --worker claude`** — it was refused as an unknown worker, although its help gives that name. Fixed: it is accepted. (`8641df3b4`)
- **`flow llm test --harness opencode`** — it reported a working endpoint as broken, because it asked for the model by OpenCode's own name. Fixed: it uses the endpoint's name for it. (`3b16a5bc1`)
- **`flow stop`** — on an instance that was not running it could end the monitor of the main Flowpad. Fixed: it ends only its own. (`6ed0710e6`)
- **Test instances on a Mac** — an instance started by Codex ended a moment after the command that started it. Fixed: it stays up. (`ee90b552f`)

## Tabs, tasks and screens

- **Tabs / session of another project** — clicking a session that `flow show` had put in this project's tabs moved the window to the session's own project, with no tab selected. Fixed: it stays, also on Back and on a reload. (`bac71e68d`)
- **Tabs / names** — the tab of a conversation, an app or an agent could lose its title when the item was updated. Fixed: it keeps it. (`2e29498a9`)
- **Tasks / opened the conversation** — "Needs you", "Open tasks" and My tasks opened a task's conversation instead of the task, so eleven tasks made from one email all opened that email. Fixed: a row opens its task. (`931527818`)
- **Context menu** — links added or removed elsewhere did not show in it. Fixed: they do. (`0f8976d6b`)
- **Projects / another workspace** — opening a project of another workspace kept the old workspace, and the project list hid the project just opened. Fixed: it opens in its own workspace. (`3ac9a18a1`)
- **Full screen / Esc** — after a click inside a page or an app, Esc did nothing and only the button left full screen; in a received file's review, Esc closed the review. Fixed: Esc leaves full screen first, everywhere. (`1ae8c6959`)
- **Apps / history** — the header of a shown app had no history button. Fixed: it has. (`1ae8c6959`)
- **A session's browser** — its card kept the site the tab was opened on, however far the page had gone. Fixed: it shows where the page is. (`e1dc5a32c`)
- **Icon packs** — two copies of one project on a computer made its icon pack fail in both; a deleted pack stayed in the list, and one with a damaged identity file raised an error. Fixed: the pack is served once, from the newest copy, and the other two work as expected. (`93eb8efa0`)
- **Cloud menu** — the names in the cloud's side bar and in the More menu were empty. Fixed: they are shown. (`21cfd7826`)
- **Tags in the cloud** — an item's details offered a tag field there that could only fail. Fixed: it is not shown. (`05750a148`)

## Speed and freezes

- **Starting Flowpad** — every start could freeze for about 16 seconds while stored data was being updated. Fixed: that work ends before anything else runs. (`9baaa1ee2`)
- **"database is locked" / schedules** — a schedule that ran in a busy moment, or another write that was just starting, could hold every other write until it failed. Fixed: each is one short write. (`9baaa1ee2`)
- **Datasets** — a read waited for every other read and write, and a sync opened all rows again for each row it added (a typical read took 5.1 seconds, a sync 9.8). Fixed: 0.41 and 2.1 seconds, with the same answers. (`9baaa1ee2`)
- **Saving** — saving an item read the whole search table to find its own entry. Fixed: it is found directly. (`9baaa1ee2`)
- **Recent sessions** — a running session was read again from its start each time. Fixed: only its new lines are read. (`9baaa1ee2`)
- **New chat** — its tab waited until the worker had started. Fixed: it opens at once. (`9baaa1ee2`)
- **Projects / switching** — selecting a project read more than that project's own items. Fixed: only its own are read. (`9baaa1ee2`)
- **Several windows** — each window asked for the same lists again, and for the AI endpoints on the hub. Fixed: they share one answer. (`9baaa1ee2`)
- **Conversation tabs** — an open conversation was watched again each time it was drawn, and each of its tabs asked separately. Fixed: once for each. (`2e29498a9`)
- **Stream Inbox / counting** — every count built each unread private message, so it got slower as they grew. Fixed: they are counted without being read. (`f75ba815c`)
- **Tag map** — reading the tags in a project's code was slow in a big project. Fixed: it takes about a quarter of the time. (`f8c299386`)
