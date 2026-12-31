---
id: af3bec48-fb67-424b-8924-048543244f4f
---
# Errors: one way everywhere

Something that does not work is shown the same way wherever it happens: **a small chip there → one card → its fix, or
Dismiss**. The footer lists them all, one line per cause. Never a toast, a banner or a page's own error panel.

| Piece | What it does |
|---|---|
| **Chip** | One or two words in the place of the status or of the buttons that cannot work: "Signed out", "Refused", "Yes not sent". Red: broken. Yellow: not finished ("Not set up"). Grey: dismissed |
| **Card** | What is wrong, whose account, since when, what waits for it, one main fix, Dismiss, and Details with the technical text. The same card from every chip of the same cause |
| **Footer list** | One line per cause with its fix, counted on the footer's mark. "Updates" below are not broken, and not counted |

## An error is worked out, never stored

`errorsOf` (`ui/src/components/errors/errors-of.ts`) makes the errors from what the app already knows: data sources,
sign-ins, automations, logged errors and the app's own warnings. So an error goes when its cause does, and cannot go
stale. Only two things are stored:

- **An answer that was not taken** (`DataSource.held_answers`, `flow_sdk/builtin/source_answers.py`). It says why, and
  is sent by itself after the next pass that reads the calendar again, unless the event was called off, is over, or was
  answered in another way since. One the calendar refused as such is not sent again by itself: its card offers Try again.
- **A dismissal**: a `NeedsYouMark` on `<what fails>/error`, with the reason as its `basis`. Another reason, or having
  worked in between, brings the error back. Dismissing a sign-in also drops the answers it held, so their events ask
  again. A logged error is removed. A warning of the app is put off until it says something else.

## One cause, one error

- A sign-in that ran out is one error, however many sources, answers and automations wait for it. It shows in all their
  places, and in Connections.
- Sources whose driver is missing are one error per driver.
- A failed automation belongs to its source's error when the run names the driver (`AutomationRun.data_driver`, read
  from the SDK's own error text) and exactly one source of that driver is in error. Else it is an error of its own.
- Shown where they happen but not counted: Flowpad's own automations, and one that is off or ended.
- A source that waits to try again by itself, or is paused, is not an error.

## Its fix

A known cause has its own: **Reconnect**, **Set up**, **Change address** (the setting its driver marks
`FieldHints.address`), **Run again**. When none is known the main button is **Diagnose & fix**. A sign-in started from a
card is waited for in all of them, also after the list is closed; **Cancel** stops waiting. What a fix found is said on
the card.

## In the code

`ui/src/components/errors/`:

| File | What it is |
|---|---|
| `app-error.ts` | `AppError`, and `placeOf`: the names of the places an error shows in |
| `errors-of.ts` | `errorsOf` and the table of code → words → fix. Pure |
| `ErrorsProvider.tsx` | works them out once per window, after the page's own content; runs the fixes and keeps what each one said. `useErrors()` |
| `use-error-at.ts` | `useErrorAt()`, `useSourceError(source)`: what is wrong at one place |
| `ErrorChip.tsx`, `ErrorCard.tsx`, `ErrorsList.tsx` | the chip, the card, the lines |
| `SourcesMark.tsx` | a page's own mark of its sources: one says what it is, several are counted and listed |

**A new place** gives its name to `placeOf` and draws `<ErrorChip shown={useErrorAt()(place)} />`. **A new cause** is a
branch in `errorsOf`. Something a person pressed that failed is told with `tell(triedError(…))`, and its error offers to
try it again.

The hub's pages use the same chips and cards. No window works the errors out there, so its footer lists what was logged,
and an error cannot be dismissed.
