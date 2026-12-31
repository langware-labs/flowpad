# Calendar views — the week and the day by the hour

precondition: a test instance is up and signed in to a hub. Its Flowpad calendar is the only one the scenario writes
to; the events it makes are removed again.

setup: the guest is a person of the hub the instance already knows. When it knows none, `[api]`
`POST /graph/contact-add` adds "Calendar Guest" (`QA_BOB_EMAIL` and `QA_BOB_HUB_ID` when set, else
`calendar-guest@local.test`), and the contact is removed at the end.

Automated (`calendar_views.md.ts`). Every test also fails on a console error or a failed request.

test 1: four views, one address
- [browser] /dock/calendar opens the Week; the tabs are Day · Week · Upcoming · Past
- [browser] Day shows one column, today; Week shows seven; Upcoming and Past are the lists
- [browser] an old ?view=past link still opens Past

test 2: go to a date
- [browser] › moves the week on by seven days, ‹ back, Today returns
- [browser] the dates in the bar open the month; a date opens that day

test 3: a new event from the grid
- [browser] next week, press an empty slot at 2 PM: New event opens on that day, 14:00 – 15:00, and the slot is marked
- [browser] a title, a guest from People (the person themself is not offered), Create event
- [browser] the event is a block on the grid and open beside it, its guest "Not answered"; Upcoming lists it

test 4: drag
- [browser] drag over an hour and a half of empty slots: New event opens with that length; Cancel
- [browser] drag the event's block two hours down: it is there, and the calendar holds the new time
- [browser] drag its lower edge an hour down: it is an hour longer
