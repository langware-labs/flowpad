---
release: 0.2.308
from: v0.2.307
to: HEAD
source_hash: 69cf97869552fd68
---

# Flowpad 0.2.308 — bug fixes

## Sessions and terminals

- **Claude sessions / a conversation moved to the background was lost sight of** — the left arrow on an empty prompt moves a Claude conversation to a new session id. Flowpad kept reading the old one, so an answered question stayed in "Needs you" and later ones were missed. Fixed: the session is followed to its new id, and restart and close end the background worker too. (`ede49af40`)
- **Claude sessions / a restart brought back an old conversation** — when that move happened while Flowpad was not following the session, the next restart resumed the old id and the tab came back without everything said since. Fixed: before a launch the session reads where its conversation was continued. (`4621adb4f`)
- **opencode / prompts not typed, turns not seen** — a prompt was never typed into a resumed opencode session, and a session back on a terminal after a chat turn was still read from its old chat transcript. Fixed. (`43364edb2`)
- **Links to files / "File not found in this session or project"** — a bare file name printed after Claude moved to a subfolder was looked for only in the folder the session started in. Fixed: it is searched by name below the session's folders; several matches are listed. (`8e50b0d8f`)
- **Links to files / a name with one dash** — a file such as `Demo-brief.pdf` was read as an entity id and never looked up. Fixed: only a type with a UUID or an @name is an id. (`8e50b0d8f`)
- **Tabs inside a session / rename dropped, drag only outwards** — a new name was not kept, a drag could only move the tab out, and "Close All But This" closed one tab at a time. A quick move into a web page could leave a drag stuck, in the top strip too. Fixed. (`602495f2c`)
- **Long terminal sessions / slow turns** — each step of a turn read the whole transcript again and held up the server. Fixed: only what was added is read. (`d97648f3b`)
- **History / slow with several windows** — one title change made every open page read every session again, each by itself. Fixed: whoever asks at the same time shares one read. (`d97648f3b`)
- **Terminal / memory while output runs** — every frame of output drew the whole terminal view again, also when hidden. Fixed: only what shows the output is drawn. (`be045fdcc`)
- **Claude sessions / idle ones held memory for days** — a session at rest kept its worker and helpers, about 370 MB each. Fixed: after two awake hours without use the worker ends, and starts again where it was when the session is opened or written to. (`fe29ac9df`)
- **Old sessions / parsed copies stayed in memory** — opening a session kept a parsed copy of its whole conversation. Fixed: only its early prompts are kept. (`7a29ae0c3`)
- **List of terminals / no owner shown, slow** — the owner was looked up by the wrong id and was missing, and the list built every session of the machine. Fixed. (`1e0738772`)
- **Session browser helper / memory** — each session's browser helper loaded far more than it used. Fixed: it holds about half. (`d6e68ab3e`)
- **Session callbacks / removing a live one** — the bin deleted the callback through a dialog that closed the whole list. Fixed: two clicks cancel it in place. (`fc354fe0c`)
- **Sessions waiting for an answer** — a session asked only to send a message also waited for the reply, woke on it and answered in the user's name. Fixed: it waits only when the user asked for that. (`db03fc8a9`)
- **Runs / preview left open** — opening another page from a run's preview left the preview over it. Fixed. (`6529ec7b7`)
- **Session files left behind** — deleting a data source left its folder under `records/data_source/`. Fixed: the folder is removed with it. (`fc8da38dc`)

## Messages and Stream Inbox

- **Stream Inbox / an empty row** — mail deleted in the mailbox while Flowpad was placing it was written anyway, and stayed as a blank row of a record that is gone. Fixed: the record is checked again before the row is written. (`4585cc3f4`)
- **Stream Inbox / a person dropped from a conversation** — counting the untrusted senders saved an older copy of the conversation, so somebody who wrote at that moment was removed from it, and a reply left them out. Fixed. (`6ea8ffa13`)
- **Messages / values missing after catching up** — a message that came on catch-up, in a bundle or in an import was not read like a live one: a Monitoring issue had no status, and a bundle could bring values only this machine may write. Fixed: all four ways use one reading. (`ab5556a17`)
- **Several windows / a change not shown** — a change to a message or conversation reached only the window that had it open. Fixed: every window gets it. (`1432deebb`)
- **WhatsApp and Telegram / unread badges cleared** — reading them through Flowpad marked the messages as read. Fixed. LinkedIn, and any site read in the person's own Chrome, still mark as read. (`58795e50f`)
- **Channels / a long read never finished** — a read stopped by its time limit saved nothing, so the next one stopped the same way for good. Fixed: the next read gets longer, and after four the source is parked and says why. (`a51660923`)
- **Channels / "signed out" after signing in again** — finding and sending refused a channel marked signed out, though the person had signed in on the page. Fixed: the channel is looked at again. (`a51660923`)
- **Message automations / wrong folder, no context** — a run started by a message worked in the rule's project or the home folder, and was not told which message it was about. Fixed: it works in the message's project and is told the message. (`b16d75588`, `bb06a3d0f`)
- **Message automations / a failed run recorded as done** — an agent that answered "I couldn't" was recorded as done, and one whose process was killed held the rule for up to 30 minutes. Fixed: both end at once as failed, with the reason. (`bb06a3d0f`)
- **Tag menu / one automation listed twice** — a conversation with two emails listed the same automation twice without saying for which message. Fixed: the list is the message's own. (`536d2af80`)
- **Conversation header / project not shown** — once a conversation had a project, its place in the header was empty and the project could not be changed there. Fixed. (`a154d29e6`)
- **Open tasks / two numbers** — the help button's list and the My tasks page counted differently, and a ticket with no task here was missing from the page. Fixed: one list. (`343207a2d`)
- **Help desk / a diagnosis looked like the reporter's words** — it was drawn as part of their message, and the request kept saying "Diagnosis: on its way". Fixed. (`719b17cb6`)
- **Agent replies / "AI model unavailable" when Flowpad Cloud was slow** — a slow answer from the cloud was told to the sender as a missing model. Fixed: it says the service did not answer in time and to try again. (`ce90dc306`, `a8262a273`)

## Calendar

- **Repeating meetings / other days stayed unanswered** — an answer went only to the one day that was clicked. Fixed: it can be for all events. (`5a25b4f47`)
- **Invitations / later days not counted** — the calendar's number counted only invitations for today. Fixed: every invitation not answered is counted. (`3288f0765`, `38c109170`)

## Pages and apps

- **Page access / asked again after every restart** — a page on a port no app owns was asked about after each restart of Flowpad. Fixed: the yes belongs to the folder its server runs from. (`1f76d174d`)
- **Page access / the question stayed after the answer** — when the answer came while a tab's connection was still opening, the question stayed over a page that already had access. Fixed. (`5a3498f33`)
- **Page access / the window's own key** — a page that was let in got Flowpad's window key, so Remove access did not end it. Fixed: each page has a key of its own. (`1686362dc`)
- **Page access / the next page started with the last one's yes** — for a moment, a page that took the place of an allowed one was treated as allowed; pressing Back could do it. Fixed. (`5b315f1cd`, `a9ee6097b`)
- **Page preview / white page** — a page opened again under a new key was loaded but stayed hidden, and a page slower than 20 seconds was hidden as well. Fixed. (`2194e1f3f`)
- **Agent start page / no access to Flowpad** — an agent's start page, a loaded web app and a registered artifact opened without a key. Fixed. (`6b0005c6c`)
- **One-file apps / nothing shown** — an app file with no `<body>` showed nothing inside a message or a panel. Fixed. (`b999c7b51`)
- **Project packages / the page waited** — a page asking for a project's packages waited until the running download and index ended. Fixed: it is answered at once and told when they are ready. (`d97648f3b`)
- **Pages / memory after closing** — the page of a closed tab was kept for as long as the window lived. Fixed: it is freed with its last tab. (`c0eb6b058`)
- **Fork page / memory** — every fork it had shown stayed loaded. Fixed: the last four stay. (`833fc62ca`)
- **Fork page / the board inside itself** — picking an issue could open the board again instead of the fork's terminal, and Start and Done were in the same place. Fixed. (`73660c6c9`)
- **Icon Builder / long names** — a long icon name ran over the text beside it. Fixed: it is shortened. (`385592ffc`)
- **Statements / the caret jumped** — when a document was rewritten on disk, the caret moved to the last block and switched it to its Code tab. Fixed. (`cadc58b95`)

## Connections and credentials

- **Connections / a deleted account stayed in the list** — until the page was reloaded. Fixed. (`d630e1b4a`)
- **Several accounts / the wrong one was used** — reads through the SDK and actions on a connection could use the first account of a provider instead of the chosen one. Fixed. (`acc47ac0a`)
- **Several accounts / reconnect took another one** — reconnecting could take over the first account of the group. Fixed: the account is checked against the one asked for. (`5122c9f7e`)
- **Several accounts / permissions shown and checked for another one** — Connections and `flow connections test` could show or check a different account's permissions. Fixed. (`762ac10ec`, `54aee2644`)
- **Editing a data source / choices of another account** — its lists were read with a different account's sign-in. Fixed: the source's own is used. (`a8262a273`)
- **Slack / a raw refusal** — with an old sign-in that lacks a permission, the list of channels showed Slack's raw error, and a source that reads everything forgot its conversations. Fixed: it offers to sign in to Slack again. (`40cea49e6`)
- **Data source form / a click outside a list closed the form** — Fixed: only the list closes. (`40cea49e6`)
- **Sources / values of another sign-in method** — a source could get an address or password saved for a method that is not the chosen one. Fixed. (`1d53beb05`)
- **Personal sources / only one way to sign in** — other sign-in methods of the credential were not offered, and a value could be saved outside Me when run in a project. Fixed. (`d9afe9ab4`)
- **Project setup / an optional credential was required** — Fixed: it stays optional, and running a suggestion does not make it required. (`6683a7ae5`)
- **Project setup / groups of one provider mixed** — skipping or undoing one group of a provider (Gmail, Drive, Calendar) could change another, and optional permissions could be asked for as required. Fixed. (`035e143d1`, `506fc4e02`)
- **Rewriting a credential / a dependency replaced** — rewriting an older credential could replace a project dependency of the same name, and a failed rewrite could not be tried again. Fixed. (`1c3634569`)
- **Disconnect / the cloud's copy** — when Flowpad Cloud could not be reached, disconnecting said it was done although the cloud's copy stayed. Fixed: it says so. (`2951d1130`)
- **Project sessions / personal values** — a session in a project could get a personal credential's value because a variable had the same name. Fixed. (`ca873aadd`)
- **First agent / email address** — where the cloud gives no email addresses, choosing Email failed after the click. Fixed: the choice is greyed out and says why. (`35dff1166`)

## Browser, desktop and server

- **Mac / Home and End scrolled the page** — in a text box with nothing to scroll. Fixed: they move the cursor. (`c5a6e9ad1`)
- **Hebrew and Arabic / side panel edges** — the edge moved away from the pointer while dragging, and the ticket's handle was off the line. Fixed. (`896771d29`)
- **Browser / blank tabs** — a browser window that was open but did not answer was started again on every request, one more blank tab each time. Fixed. (`0eca2fb1d`)
- **Browser / "opened" with nothing shown** — `flow browser front` in the person's own Chrome brought up a window on any page and said it opened the right one. Fixed: it takes an address, or says it cannot. (`afb960264`)
- **Browser check / no browser selected right after it** — the check said it ended before its result was saved. Fixed. (`85ad63076`)
- **Browser / reserved memory** — each browser Flowpad starts held a tenth of the computer's memory for nothing. Fixed. (`3b115a87f`)
- **Server / memory after many reads at once** — each database connection kept up to 64 MB. Fixed: 8 MB. (`98a6e44f5`)
- **Window / progress messages kept** — every progress step was kept for as long as the page was open. Fixed: only the last one. (`dec2bc3d0`)
- **Server log / memory shown too low** — the line left out memory that is compressed or swapped, and was missing on a machine that had just started. Fixed. (`0c8041573`, `17e5892dd`)
- **Freeze reports / the server check always failed** — Fixed: it answers. (`261a8e3e0`)
- **Connected machine / a paused download was dropped** — a quiet connection was closed for its age. Fixed: only the one unused for longest makes room when all are taken. (`60281c947`)
- **Named instances / never ended** — a session at rest kept an instance running for days. Fixed. (`b5386c543`)
- **Development page server / memory** — it could grow to 3 GB. Fixed: it has a limit. (`20ff3ef4a`)

## Limits

- **Tasks / more runs than allowed** — tasks created together could all start, over the limit of the one who created them. Fixed. (`eaff4f247`)
- **Session callbacks / more than 20, links lost** — callbacks set at once were all accepted, and most of their links to the session were lost. Fixed. (`41b064fdb`)
- **Session callbacks / no end** — an update could remove the end of a repeating callback. Fixed. (`069c69bd7`)
- **Tag rules / the limit per minute started over** — after editing or indexing the rule, and it was not asked for rules on tagged messages. Fixed. (`5e9ac9682`, `4907cd1b6`)
- **Schedules / too short** — a repeat of one second, zero or less was accepted. Fixed: ten seconds at least. (`827fb2ee8`)
- **Paused source / still sent** — a send, a reply or a new conversation went out through a paused source. Fixed: refused. (`2def9ce5f`)
- **Blocked people / could still be written to** — a send to an address on a source's blocked list went out. Fixed: refused. (`a610d006c`)

## Safety

- **Untrusted senders / not held** — a message was let through without the user's approval when it carried a live session's id or came from an agent that is not ours, and a sender an agent refuses could still start a classification and an automation. Fixed: held like any stranger's. (`3c5536c76`, `14942dc4f`, `491d3a2e0`)
- **Untrusted senders / woke a waiting session** — a message held for approval counted as the reply. Fixed: it wakes the session only once it is let in. (`89d5bd90e`)
- **Gmail / forged sender** — mail the receiving server had found forged was taken as from the address it claimed. Fixed: it names no sender. (`cd4163f4b`)
- **Sender names / read as instructions** — a name could be written so that an agent or a waiting session read it as Flowpad's own words. Fixed. (`e8234a183`, `cc0d705ea`)
- **Received messages / an app or another agent** — a message could bring a page that counted as posted here, or name any agent to run. Fixed: both are ignored. (`f47dddf39`, `9967e8215`, `df91c6e2e`)
- **Received bundles / files outside the bundle** — a bundle could name a folder or an attachment outside itself. Fixed: refused or skipped. (`6bc5e4921`, `c0d0461b4`)
- **Updates from the cloud / rows made here** — an update could change or delete a rule or project that never left this machine, and a rule made by the cloud started turned on. Fixed: such rows are left alone, and the rule starts off. (`514cd1591`, `386d95519`)
- **Projects / code run with nobody asking** — an app that came with a project ran its install and start commands on the first open, and a project's own data driver was loaded by the background reader or by a web request. Fixed: both wait for the user's yes. (`6a4165816`, `c37f1d00c`, `03534e7a6`)
- **Signing in** — a link could sign a signed-out machine in to another account, change its runtime, sign it out, or show its own markup on the error page; a sign-in link carried the machine's own token. Fixed. (`cedea0de5`, `70f739dc9`, `eb2958229`, `dc5dd1566`, `fb35a2ee9`)
- **Local access** — another computer on the network could be taken for this one's user. Fixed: only this machine. (`9fbf16056`)
- **Links from other sites** — a link could add an entry to the ping list, open a local file with an app, or show a local page as Flowpad's own. Fixed. (`9d7effbea`, `3d1538150`, `c990faa95`)
- **Pages with access / more than they were given** — a page could get a second key, send events, deliver a channel message, approve a device, use a shared secret, or read the window's key. Fixed: these take Flowpad's own window or this machine. (`4e4adc5ad`, `65016774f`, `58d60d3ce`, `f07d3c49c`, `99656b6b3`, `ef1182c67`, `4f56b5106`)
- **Calls over the live connection** — they were not checked as the caller who opened it. Fixed. (`bff5d6151`)
- **Cloud machines / requests from other sites** — another site could act as a signed-in visitor. Fixed. (`f4c5862b9`)
- **Connected machine / any port** — `flow connect` let the cloud reach any port of the machine. Fixed: only its Flowpad's. (`60281c947`)
- **Contact matching / more access than it needs** — the agent that matches a sender to a contact could run commands and saw stored credentials. Fixed: it only reads and answers. (`74e79211d`)
