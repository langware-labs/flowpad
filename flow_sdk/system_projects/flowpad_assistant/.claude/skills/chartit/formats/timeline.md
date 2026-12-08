# timeline — who did what, when, and how long it took

A chart type of the chartit skill: read `../SKILL.md` first — it sets the folder, the shared rules and how a
chart is indexed, linked, shown and verified. This file adds only what a `timeline` chart needs.

Use it for a journey over time: a person's session in an app, an agent's run, an incident, a deploy. Each
actor is a lane; time runs left to right; the stages of the journey are bands across every lane; waits and
problems stand out.

The file: `timeline.json`, checked against `chartit.timeline`. Start from
`templates/timeline/example.timeline.json`.

```json
{"title": "Noa makes her first movie",
 "start": "2026-12-08T16:26:00+00:00",
 "lanes": [
   {"id": "noa", "label": "Noa", "kind": "person"},
   {"id": "agent", "label": "Spielberg", "kind": "agent"},
   {"id": "studio", "label": "Studio tools", "kind": "tool"}],
 "phases": [{"label": "The method", "from": "0:00", "to": "4:00"},
            {"label": "8-second test", "from": "4:00", "to": "24:00"}],
 "events": [
   {"at": "4:01", "lane": "noa", "label": "Wants anime", "kind": "action"},
   {"at": "7:08", "lane": "studio", "label": "Frame: opening", "kind": "work", "seconds": 19},
   {"at": "20:44", "lane": "studio", "label": "Film test clip", "kind": "work", "seconds": 126, "status": "slow",
    "note": "Veo connection dropped once and was retried · server.log 16:46:42"},
   {"at": "39:56", "lane": "studio", "label": "Frame 3 refused", "kind": "work", "status": "problem",
    "note": "image.generate rate_limited; retried after 60 s"}]}
```

How it reads:

- **Time is `at` from `start`**: `M:SS` or `H:MM:SS`, or a full ISO date-time. The axis shows the clock time
  over each tick, with the time from the start under it. Events need not be in order; the drawing sorts them.
- **`seconds` makes a bar** (work that took time, a wait); without it the event is a dot (a click, an
  answer). Hover shows the label, the time, how long it took and the `note`.
- **`kind`** sets the mark: `action` (a filled dot), `reply` (a hollow dot), `work` (a bar), `wait` (a
  hatched bar), `milestone` (a diamond across the lane). The lane's `kind` (`person`, `agent`, `tool`,
  `model`, `system`) sets its colour.
- **`status`** marks what went wrong: `problem` (red) or `slow` (amber). Every status needs a `note` saying
  why, with its evidence (a log line, `file:line`) — the check refuses a status without one.
- **Silences are found, never written.** A stretch of 60 s or more with nothing on any lane, ended by the
  system rather than by a `person` lane, is drawn as a grey **silent** band with its length: someone was
  waiting on the system with nothing on screen. A gap a person ends is them reading or thinking — not marked.
- **The frame stays put, at one size on screen.** The time scale runs along the top and bottom edges: big labelled
  ticks — each one time, centred on its tick: the clock time, and under it the time from the start
  (`+10:00`) — with short unlabelled ticks between, the step chosen for the
  zoom (an hour down to 5 s); the stage names sit on top; the lane names stay pinned on
  the left — like a spreadsheet's frozen row and column, at any zoom and pan.
- **Annotations are off when the chart opens.** Hover anywhere on a lane (its name or its row) to preview its annotations;
  click it, or the toggle at the right of its name, to keep them on — any number of lanes at once. With lanes on its marks stand out, the others fade, and the strip under
  the lanes spells out each of its events — a leader line from the mark down to its numbered label, in
  the lane's colour (a problem in red, its line dashed). Labels keep their size on screen at any zoom and are laid out again on
  every zoom, each on the highest row where it touches nothing — none overlap. The toggle shows which lanes are on: filled in the lane's colour (and its
  name highlighted) when on, empty when off. Click the lane again to clear it.
- Labels are short (the check warns past 28 characters); the detail is the `note`.

Check, then write the HTML copy:

```bash
python3 -I <this skill>/templates/timeline/check_timeline.py "$D"
python3 -I <this skill>/templates/timeline/export_html.py "$D"   # → $D/<name>.html
```

The Flowpad chart editor does not draw this format yet: it shows "needs a newer Flowpad". The HTML copy
is the chart — show it with `flow show file "$D/<name>.html"`.

Size: up to about 8 lanes and 300 events. A longer run: one chart per stage, the overview's milestones
naming them in `note`.

## From a session transcript

An agent's session is a timeline already: every user message, reply and tool call has a timestamp. Build
the events from the transcript (the person's messages on their lane, the agent's replies on its lane,
each tool call as a `work` bar from its start to its end on the lane of what it called), and the stages
from what the app recorded (a phase change, a step approved). Never invent a time: an event with no
timestamp in the source is left out, and the note says where each time came from.
