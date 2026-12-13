---
release: 0.2.278
from: v0.2.277
to: v0.2.278
source_hash: 77d36a17b763521b
---

# Flowpad 0.2.278 — bug fixes

- **Documents** — a click between two rendered blocks put the caret in the doc's title, so typing edited the title. Fixed: the caret lands there and typing starts a paragraph. (`35526c8ac`)
- **Documents** — select-all inside a card's click-to-edit field selected the whole document, so the next key replaced it. Fixed: it selects the field. (`e3c4218bb`)
- **Upgrade** — a page left open across an update was replaced by the error screen when a footer chip read a field the new server no longer sends. Fixed: each footer chip has its own error boundary, and the top bar offers a reload. (`a1aab0ed1`)
- **Profile pictures** — avatars fell back to initials because Google answered 429 to a localhost referrer. Fixed: picture requests send no referrer. (`32f42eabd`)
- **Projection** — an asset whose files link outside the checkout was accepted. Fixed: projection refuses it. (`174a2d02f`)
- **Pages** — inside a framed shell, after the app navigated within itself, every call answered 403 because the frame did not read the key from `?stateKey=`; a project saved under Flowpad's own state lost its kinds on the next restart. Fixed: the key is read from the URL, and such a project is refused. (`3dbf3ec60`)
- **Mockify** — a decision written as {id, text} crashed the element-comment panel, which opened empty. Fixed: the build rejects a decision without question and the bar renders a malformed one blank. (`6e2132366`)
- **Setup** — every setup check failed (git, Python and Node reported missing) because uvloop refuses process_group on spawns. Fixed: shells and commands get their own group via preexec_fn. Since: 0.2.277. (`a430d236a`)
