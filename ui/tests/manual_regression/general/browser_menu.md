The footer's browser menu lists this machine's browsers, one row per browser profile (docs/browser-drivers.md).
Each row shows one state word, decided on the backend. Flowpad's internal browser is never a row. Structural
only: no LLM, no browser is started. Test 5 makes a browser of Flowpad's own and deletes it. Which browsers exist differs per machine, so the rows are checked against
what the project's `browser-status` action answers.

test 1: The menu shows one row per browser, each in a known state
- [api] GET {API}/api/v1/graph/project/<project id>/browser-status and keep `browsers`, `selected` and `session`
- [browser] navigate to {APP_URL}/dock/home and click data-testid="footer-browser-chip"
- [browser] validate data-testid="browser-picker" is visible
- [browser] validate there is one data-testid="browser-row-<id>" per browser that is not hidden, and none for a browser whose owner is flowpad and whose driver is the internal one
- [browser] validate each row's data-state is one of setup_required | ready | connected | failing
- [browser] validate the row of `selected` has data-selected; with none selected, validate data-testid="browser-none" is shown and no row is selected
- [browser] validate each row has the one button its `action` names: Set up, Install, Open, or Show for a connected browser
- [browser] validate a row that needs setup cannot be clicked

test 2: A browser of the person's own is set up on its own setup page
- [browser] on a row whose state icon says "setup required", click Set up; validate it asks browser-open with setup=true (the window it opens is answered by a stub)
- [api] GET the setup page; validate it is the SDK page, sets the HttpOnly browser cookie, and whoami then answers that browser's id
- [api] POST browser-name with a name (what the page's Save calls); validate the browser has it and no longer needs one
- [api] when no browser was selected before, validate the named browser is now `selected`
- [api] POST browser-name with an empty name; validate it is refused (400)
- [file] remove the name from the instance's preferences.json and put the selected browser back (the cleanup)

test 3: A browser is renamed, hidden and shown again
- [browser] on a row, hover its name and click the pencil (a browser that cannot be picked: open "more" and choose Rename); type a new name and press Enter
- [browser] validate the row shows the new name and its id did not change
- [browser] on a row that is not the selected one, open "more" and choose Hide; validate the row is gone
- [browser] click All; validate the row is back, its state icon is the hidden one and it has a Show button
- [browser] click Show, then Active; validate the row is listed again
- [api] clear the name (the cleanup)

test 4: Picking a row selects it on this computer
- [browser] click a row that is set up and is not the selected one
- [browser] validate that row now has data-selected, and `browser-status` answers it as `selected`
- [api] validate the internal browser is refused by set-browser (400)
- [api] put the selected browser back (the cleanup)

test 5: A browser made, renamed and deleted outside the menu shows at once
- [browser] install a page clock and stop it, so the menu's own 5-second check never runs; open the menu
- [api] POST browser-create {name: "QA made <time>"}; validate a row with that name appears, with an Open button
- [cli] flow browser rename <its id> "QA phone <time>"; validate the same row shows the new name
- [cli] flow browser delete <its id> --yes; validate the row is gone, and no row is selected that was not before
