---
release: 0.2.277
from: v0.2.276
to: v0.2.277
source_hash: 767e147e06c754b6
---

# Flowpad 0.2.277 — bug fixes

- **Hosted apps** — an app's own module imports were refused by the page key with a 403, so the app sat on "Loading". Fixed: a same-origin GET module-script load is allowed. (`55c45fad1`)
- **App launch** — the app opened by a link in another app or by a browser extension got no page key and sat on a spinner with a warning. Fixed: any top-level document load that is not same-origin gets the key. (`501320f21`)
- **Chat list** — a finished turn followed by an away summary showed the unknown mark. Fixed: it reads complete. (`e44b7fa90`)
