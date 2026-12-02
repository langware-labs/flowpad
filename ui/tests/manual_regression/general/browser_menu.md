The footer's browser menu lists this machine's browsers, one row per browser profile (docs/browser-drivers.md).
Each row shows one state word, decided on the backend from the browser's first transport. Structural only: no
LLM, no browser is started. Which browsers exist differs per machine, so the rows are checked against what the
project's `browser-status` action answers.

test 1: The menu shows one row per browser, each in a known state
- [api] GET {API}/api/v1/graph/project/<project id>/browser-status and keep `browsers`
- [browser] navigate to {APP_URL}/dock/home and click data-testid="footer-browser-chip"
- [browser] validate data-testid="browser-picker" is visible
- [browser] validate there is one data-testid="browser-row-<id>" per browser that is not hidden
- [browser] validate each row's data-setup is ready | needs_setup, data-connection is live | idle | failed, and data-status is one of unsupported | needs_setup | failed | live | idle
- [browser] validate the row of `effective_browser` has data-selected
- [browser] validate each row has one button by what is missing: Set up (needs a name), Install (needs the extension), else Open
- [browser] validate a row that needs setup cannot be clicked

test 2: A browser of the person's own is set up on its own setup page
- [browser] on a row that says "setup required", click Set up; validate it asks browser-open with setup=true (the window it opens is answered by a stub)
- [api] GET the setup page; validate it is the SDK page, sets the HttpOnly browser cookie, and whoami then answers that browser's id
- [api] POST browser-name with a name (what the page's Save calls); validate the browser has it and no longer needs one
- [api] POST browser-name with an empty name; validate it is refused (400)
- [file] remove the name from the instance's preferences.json (the cleanup)
- [browser] on the "Flowpad integrated browser" row, click Open; validate browser-open answers a `url` and opened=false, and the setup page opens as a Flowpad web tab (no Chrome window comes up)

test 3: A browser is renamed, hidden and shown again
- [browser] on a row, open "more" and choose Rename; type a new name and press Enter
- [browser] validate the row shows the new name and its id did not change
- [browser] on a row that is not the selected one, open "more" and choose Hide; validate the row is gone
- [browser] click All; validate the row is back, says "hidden" and has a Show button
- [browser] click Show, then Active; validate the row is listed again
- [api] clear the name (the cleanup)

test 4: Picking a row makes it the project default on this computer
- [browser] click a row a session can be given that is not the selected one
- [browser] validate that row now has data-selected and the header says "Your pick on this computer"
- [browser] click "Use the project's choice"; validate the first row is selected again
