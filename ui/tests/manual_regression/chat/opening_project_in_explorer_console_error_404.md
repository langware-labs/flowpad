---
id: 785b77bf-c38d-55d4-8f35-96f4adfe3ff1
---

test 1: Opening file explorer (Files tab) does not produce 404 console errors (FLOWPAD-1643)
- dismiss the first-run setup modal
- navigate to {APP_URL}/dock/explorer
- wait for the mounted app shell (`[data-testid="top-nav-bar"]`, `[data-dock]` or `main`) to be visible and the page to show text
- check console for 404 / "not found" errors
- validate no 404 errors appeared in console
